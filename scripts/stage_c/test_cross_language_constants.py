"""Contract & self-consistency guards for playtrace-experiments.
Validates internal stage_c constants and, when a `playtrace` binary is available, checks live CLI+JSON agreement
via `playtrace config check --json` and `playtrace version --json` (never scraping Rust source files)."""
import os, re, subprocess
from pathlib import Path

import pytest

import exp_ledger, exp_row, exp_runstore, experiment, note_method, relay_lib
from conftest import make_world
from exp_db import ExperimentError

REPO = Path(__file__).resolve().parents[2]
STAGE = Path(__file__).resolve().parent
RELAY_SH = (STAGE / "relay.sh").read_text()

CORE_END_REASONS = {
    "goal_reached", "lost", "tick_budget", "player_stuck", "step_budget",
    "quit", "closed_by_harness", "adapter_failed", "turn_cap",
}


def world(tmp_path, top="", arm=""):
    m = make_world(tmp_path)
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\n" + top, 1).replace('readers = 2\n[[arm]]', "readers = 2\n" + arm + "[[arm]]", 1))
    return m


@pytest.mark.parametrize("top,arm,why", [
    ('budget_shown = "sometimes"\n', "", "budget_shown"), ("", 'budget_shown = "always"\n', "budget_shown"),
    ("note_limit = 0\n", "", "note_limit"), ("", "note_limit = 4001\n", "note_limit"), ("note_limit = -5\n", "", "note_limit"),
    ("turn_cap = 0\n", "", "turn_cap"), ("max_resumes = 0\n", "", "max_resumes"), ("", "max_resumes = 0\n", "max_resumes"),
    ("history_steps = 0\n", "", "history_steps"), ("", 'told_placement = "never"\n', "told_placement"),
    ("", "step_deadline_secs = 0\n", "step_deadline_secs"), ("rebuild_secs = 0\n", "", "rebuild_secs"),
    ("", "turn_cap = 39\n", "below the step budget"),
    ("turn_cap = 10\n", "", "below the step budget"), ("", "step_budget = 50\nturn_cap = 49\n", "below the step budget"),
])
def test_a_manifest_the_binary_would_refuse_is_refused_when_it_loads(tmp_path, top, arm, why):
    with pytest.raises(ExperimentError, match=why):
        experiment.load(world(tmp_path, top, arm))


@pytest.mark.parametrize("top,arm", [
    ('budget_shown = "every_step"\nnote_limit = 4000\nturn_cap = 40\nstep_deadline_secs = 1\nrebuild_secs = 1\ncontinue_until_budget = true\nmax_resumes = 1\ntold_placement = "every_turn"\nwhy = true\nhistory_steps = 1\n', ""),
    ("", 'budget_shown = "hidden"\nnote_limit = 1\nturn_cap = 120\n'),
    ("turn_cap = 50\n", "turn_cap = 40\nstep_budget = 40\n"),
])
def test_a_manifest_inside_the_binarys_limits_loads(tmp_path, top, arm):
    experiment.load(world(tmp_path, top, arm)).plan_rows()


def test_keys_nothing_reads_are_refused(tmp_path):
    for top, arm in (("route = []\n", ""), ("progress_stop_room = 10\n", ""), ("", "recognition = true\n")):
        with pytest.raises(ExperimentError, match="unknown key"):
            experiment.load(world(tmp_path, top, arm))


def test_end_reasons_used_by_python_are_known():
    import cycle_status
    known = CORE_END_REASONS | {"adapter_error"}
    assert set(cycle_status.ADAPTER_ENDS) == {"adapter_failed", "adapter_error"}
    for name in ("cycle_status.py", "exp_verify.py", "exp_rehearsal.py"):
        used = set()
        for line in (STAGE / name).read_text().splitlines():
            used |= set(re.findall(r'end_reason["\)\s]*[=!]=?\s*"(\w+)"', line))
            if "end_reason=" in line:
                used |= set(re.findall(r'else "(\w+)"', line))
            if "ADAPTER_ENDS =" in line or "FULL_ENDS =" in line or "for er in (" in line:
                used |= set(re.findall(r'"(\w+)"', line))
        assert used and used <= known, (name, sorted(used - known))


def test_ledger_statuses_are_the_ones_the_relay_can_write():
    cs = (STAGE / "cycle_status.py").read_text()
    status_of = cs[cs.index("def status_of"):cs.index("def end_reason")]
    produced = set(re.findall(r'return "(\w+)"', status_of)) | set(re.findall(r'status = "(\w+)"', cs[cs.index("def row("):cs.index("def _test")]))
    produced |= set(re.findall(r'st\["status"\] = "(\w+)"', (STAGE / "relay_lib.py").read_text()))
    assert produced == set(exp_ledger.STATUSES), sorted(produced ^ set(exp_ledger.STATUSES))
    named = set(re.findall(r"\b(INVALID_\w+|unknown_model)\b", RELAY_SH))
    assert named and named <= set(exp_ledger.STATUSES), sorted(named - set(exp_ledger.STATUSES))


def test_the_note_failure_values_relay_sh_branches_on_exist():
    case = re.search(r"case \$nf in (.*?) esac", RELAY_SH).group(1)
    patterns = set(re.findall(r"\b([a-z_]+)\*\)", case)) | set(re.findall(r"\b([a-z_]+)\*\|", case))
    assert patterns == {"cost_over_ceiling", "cost_unknown", "launcher_failed", "model_mismatch"}
    assert patterns <= set(note_method.VERDICT_ORDER)
    assert set(note_method.NOTE_FAILURES) == {
        "none", "recap_failed", "no_note", "truncated", "cost_over_ceiling", "model_mismatch",
        "undeclared_call", "launcher_failed", "cost_unknown", "turn_cap", "notes_unstamped",
        "command_failed", "bad_output",
    }
    src = (STAGE / "note_method.py").read_text()
    body = src[src.index("def _run("):src.index("def _read_output")] + src[src.index("def _verdict"):src.index("# ----------------------------------------------------------------", src.index("def _verdict"))]
    assigned = set(re.findall(r'(?:failure|verdict)\s*=\s*"(\w+)"', body)) | set(re.findall(r'False, "(\w+)"', body))
    assert assigned <= set(note_method.NOTE_FAILURES), sorted(assigned - set(note_method.NOTE_FAILURES))


def test_the_store_table_keys_the_relay_writes_pass_core_config_check(tmp_path):
    m = world(tmp_path, "".join("%s\n" % l for l in (
        'budget_shown = "start"', "claims_told = true", "note_limit = 300", "turn_cap = 90",
        "step_deadline_secs = 100", "rebuild_secs = 200", "continue_until_budget = true",
        "max_resumes = 7", 'told_placement = "system"', "why = true", "history_steps = 3",
        'goal = "won[by=me]"', 'goal_text = "Win"', 'lose = "fail"', "tick_budget = 50",
    )))
    cfg, out = tmp_path / "arm.toml", tmp_path / "run.toml"
    cfg.write_text('preset = "read"\n')
    relay_lib.run(["runconfig", str(m), "1", str(cfg), str(out)])
    import tomllib
    written = set(tomllib.loads(out.read_text())["store"])
    assert written == set(experiment.RUN_SETTINGS) | {"step_budget", "transport"}

    bin_ = exp_runstore.resolve_default_bin()
    if not os.access(bin_, os.X_OK):
        pytest.skip(f"no playtrace binary at {bin_}")
    checked = exp_runstore.config_check(bin_, out, workspace=tmp_path)
    assert len(checked["config_sha256"]) == 64
    assert checked["store"]["note_limit"] == 300
    assert checked["store"]["step_deadline_secs"] == 100
    assert checked["store"]["rebuild_secs"] == 200

    empty = tmp_path / "empty.toml"
    empty.write_text("")
    defaults = exp_runstore.config_check(bin_, empty, workspace=tmp_path)["store"]
    assert defaults["step_deadline_secs"] == exp_row.DEFAULT_STEP_DEADLINE_SECS
    assert defaults["rebuild_secs"] == exp_row.DEFAULT_REBUILD_SECS

    ver = exp_runstore.version_info(bin_, workspace=tmp_path)
    assert ver["schema_sha"] == exp_runstore.schema_sha(bin_, workspace=tmp_path)


def test_claude_mcp_launcher_refuses_too_low_tool_timeout(tmp_path):
    bin_ = exp_runstore.resolve_default_bin()
    if not os.access(bin_, os.X_OK):
        pytest.skip(f"no playtrace binary at {bin_}")
    game = tmp_path / "game"
    game.mkdir()
    (game / "playtrace.toml").write_text(f'adapter = ["python3", "{REPO / "tests" / "mock_adapter.py"}"]\nhash_interval = 30\n')
    ws = tmp_path / "ws"
    ws.mkdir()
    env = dict(os.environ, PLAYTRACE_WORKSPACE=str(ws))
    subprocess.run([bin_, "workspace", "init"], check=True, env=env, capture_output=True)
    new_out = subprocess.run([bin_, "new", str(game), "--start", "level1"], check=True, env=env, capture_output=True, text=True).stdout
    run_dir = next(l[4:] for l in new_out.splitlines() if l.startswith("run "))
    need = subprocess.run([bin_, "mcp-timeouts", run_dir], check=True, env=env, capture_output=True, text=True).stdout.strip()
    script = REPO / "players" / "claude-mcp" / "run-child.sh"
    base_env = {"PLAYTRACE_BIN": bin_, "PLAYTRACE_RUN": run_dir, "PLAYTRACE_MODEL": "haiku", "PATH": "/nonexistent"}
    low = subprocess.run(["/bin/bash", str(script), "1", "x"], env={**base_env, "MCP_TOOL_TIMEOUT": "1000"}, capture_output=True, text=True)
    assert low.returncode != 0 and "below the" in low.stderr and need in low.stderr
    ok = subprocess.run(["/bin/bash", str(script), "1", "x"], env={**base_env, "MCP_TOOL_TIMEOUT": need}, capture_output=True, text=True)
    assert "below the" not in ok.stderr
