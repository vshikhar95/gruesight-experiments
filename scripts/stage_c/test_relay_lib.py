"""The relay's ledger commands on the workspace database, and the legacy reader (design D4, D13, D14, C9)."""
import inspect, json, os, re, subprocess, sys
from pathlib import Path

import pytest

import exp_ledger, experiment, relay_lib
from conftest import ledger_row, run_id
from exp_db import ExperimentError
from test_gates import counts_for

HERE = Path(__file__).resolve().parent
RELAY_LIB, EXPERIMENT = str(HERE / "relay_lib.py"), str(HERE / "experiment.py")
OK = dict(plan_idx=3, run_id=run_id(3), status="ok", cost=0.1, model="haiku", wall_start="2026-01-02T03:04:05Z")


def cli(script, *args, stdin=None, bin=None):
    env = dict(os.environ, **({"PLAYTRACE_BIN": str(bin)} if bin else {}))
    return subprocess.run([sys.executable, "-I", script, *map(str, args)], input=stdin, capture_output=True, text=True, env=env)


def rejected(exp):
    p = exp.dir / "rejected.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


# ---- the legacy reader ----

def test_legacy_rows_keep_old_names(started):
    started.dir.mkdir(parents=True, exist_ok=True)
    (started.dir / "ledger.jsonl").write_text('{"idx": 1, "acts": 3, "reflect_cost": 0.5, "writer_cost": 0.25}\n')
    assert exp_ledger.rows(started, legacy=True) == [{"idx": 1, "acts": 3, "reflect_cost": 0.5, "writer_cost": 0.25}]


# Tools that still read the old file. None: the tools of finished experiments moved to scripts/legacy/, which this scan does not cover.
LEGACY_TOOLS = {}


def test_only_the_legacy_reader_mentions_the_old_file():
    """Every non-test file under scripts/stage_c, whatever its extension, is free of the old file's name, except exp_ledger.py (in `rows`) and LEGACY_TOOLS."""
    files = [p for p in HERE.rglob("*") if p.is_file() and "__pycache__" not in p.parts and not p.name.startswith("test_") and p.name != "conftest.py"]
    assert {p.name for p in files} >= {"relay.sh", "relay_lib.py", "exp_ledger.py"} | set(LEGACY_TOOLS)   # the scan sees what it should
    mentions = {p.name for p in files if "ledger.jsonl" in p.read_text(errors="replace")}
    assert mentions - {"exp_ledger.py"} == set(LEGACY_TOOLS), "a file mentions the old ledger file, or a legacy tool no longer does: %s" % sorted(mentions ^ set(LEGACY_TOOLS))
    assert (HERE / "exp_ledger.py").read_text().count("ledger.jsonl") == inspect.getsource(exp_ledger.rows).count("ledger.jsonl") > 0


# ---- total ----

def test_total_counts_rejected(started):
    exp_ledger.insert_row(started, ledger_row(1, cost=0.5, note_launched=True, note_cost=0.25, probe="recognition", probe_cost=0.125))
    p = cli(RELAY_LIB, "total", started.manifest_path)
    assert (p.returncode, float(p.stdout)) == (0, 0.875), p.stderr
    with pytest.raises(ExperimentError):   # a refused row is spend all the same
        exp_ledger.insert_row(started, ledger_row(1, cost=2.0))
    assert float(cli(RELAY_LIB, "total", started.manifest_path).stdout) == 2.875


@pytest.mark.parametrize("bad", [{"cost": None}, {"cost": 0.5, "note_launched": True}, {"cost": 0.5, "probe": "recognition"}])
def test_total_fails_closed_on_a_ledger_row_without_a_cost(started, bad):
    exp_ledger.insert_row(started, ledger_row(1, **bad))
    p = cli(RELAY_LIB, "total", started.manifest_path)
    assert p.returncode == 1 and "spend unknown" in p.stderr and p.stdout == ""


def test_total_fails_closed_on_a_rejected_line_without_a_cost(started):
    with pytest.raises(ExperimentError):
        exp_ledger.insert_row(started, {"idx": 1, "arm": "none", "role": "reader", "status": "bogus"})   # refused for the status, and it has no cost
    p = cli(RELAY_LIB, "total", started.manifest_path)
    assert p.returncode == 1 and "rejected line 1" in p.stderr
    (started.dir / "rejected.jsonl").write_text("not json\n")
    assert cli(RELAY_LIB, "total", started.manifest_path).returncode == 1


# ---- experiment.py row ----

def test_rows_are_built_from_typed_values(started, fake_bin):
    bin = fake_bin({run_id(3): counts_for(3)})
    p = cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps(OK), bin=bin)
    assert p.returncode == 0, p.stderr
    row = json.loads(p.stdout)
    plan = started.plan_rows()[2]
    assert row["idx"] == 3 and all(row[k] == plan[k] for k in ("arm", "role", "seq", "config_sha256", "manifest_sha256", "step_budget"))
    assert {k: row[k] for k in counts_for(3)} == counts_for(3)      # the counts are run-counts', byte for byte
    assert exp_ledger.rows(started) == [row] and rejected(started) == []
    # a cost as a string is refused before the insert (and recorded as a lost row)
    for given, why in ((dict(OK, plan_idx=4, run_id=run_id(4), cost="0.12"), "cost"), (dict(OK, plan_idx=4, run_id=run_id(4), steps=40), "derived"),
                       (dict(OK, plan_idx=4, run_id=run_id(4), arm="none"), "derived"), (dict(OK, plan_idx=4, run_id=run_id(4), bogus=1), "unknown"),
                       (dict(OK, plan_idx=99), "plan row"), (dict(OK, plan_idx=4, run_id=None), "run_id")):
        p = cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps(given), bin=bin)
        assert p.returncode == 2 and why in p.stderr, (given, p.stderr)
    assert [r["idx"] for r in exp_ledger.rows(started)] == [3] and len(rejected(started)) == 6
    # a run the store does not know: no row, and a rejected line
    p = cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps(dict(OK, plan_idx=5, run_id=run_id(5))), bin=bin)
    assert p.returncode == 2 and "run-counts" in p.stderr and len(rejected(started)) == 7
    assert cli(EXPERIMENT, "row", started.manifest_path, stdin="[1]", bin=bin).returncode == 2
    assert cli(EXPERIMENT, "row", started.manifest_path, stdin="{", bin=bin).returncode == 2


def test_a_status_that_disagrees_with_the_run_stores_end_is_refused(started, fake_bin):
    """Status comes from the exported trace, the end reason from the store: `ok` for a run the store says the adapter failed on (or `INVALID_adapter` for one it says did not) is refused."""
    def add(n, status, end):
        c = dict(counts_for(n), end_reason=end)
        return cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps(dict(OK, plan_idx=n, run_id=run_id(n), status=status)), bin=fake_bin({run_id(n): c}))
    for n, status, end in ((1, "ok", "adapter_failed"), (2, "INVALID_adapter", "step_budget")):
        p = add(n, status, end)
        assert p.returncode == 2 and "disagrees with the run store" in p.stderr, (status, end, p.stderr)
    assert len(rejected(started)) == 2 and exp_ledger.rows(started) == []
    for n, status, end in ((3, "INVALID_adapter", "adapter_failed"), (4, "ok", "step_budget"), (5, "INVALID_replay", "adapter_failed"), (1, "ok", "turn_cap")):
        assert add(n, status, end).returncode == 0, (status, end)


def test_a_run_that_failed_to_start_has_a_row_without_counts(started, fake_bin):
    given = {"plan_idx": 2, "status": "INVALID_adapter", "cost": 0.0}
    p = cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps(given), bin=fake_bin({}))
    assert p.returncode == 0, p.stderr
    row = json.loads(p.stdout)
    assert "steps" not in row and "run_id" not in row and row["arm"] == started.plan_rows()[1]["arm"]


def test_a_second_try_takes_the_plan_fields_of_its_plan_row(started, fake_bin):
    n = len(started.plan_rows())
    w = next(p for p in started.plan_rows() if p["role"] == "writer")
    given = dict(OK, plan_idx=w["idx"], idx=n + 1, run_id=run_id(9), chain_try=2)
    p = cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps(given), bin=fake_bin({run_id(9): counts_for(9)}))
    row = json.loads(p.stdout)
    assert (row["idx"], row["chain"], row["seq"], row["chain_try"]) == (n + 1, w["chain"], w["seq"], 2)


# ---- the relay_lib subcommands ----

def rl(*args):
    p = cli(RELAY_LIB, *args)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def test_relay_lib_queries_read_the_database(started, fake_bin):
    m = started.manifest_path
    n = len(started.plan_rows())
    w = next(p for p in started.plan_rows() if p["role"] == "writer")   # ref arm, chain 1, seq 1
    assert rl("nextidx", m) == str(n + 1) and rl("hastry", m, "ref", 1, 1) == "0" and rl("state", m, "ref") == "0 - 0 0"
    assert rl("slot", m, "ref", 1, 1, 1) == "- - - -" and rl("chainended", m, "ref", 1, 1) == "0"
    base = dict(arm="ref", role="writer", chain=1, seq=1, status="ok", cost=0.1)
    exp_ledger.insert_row(started, dict(base, idx=w["idx"], run_id=run_id(1), ticks=77, note_ok=False))
    assert rl("hastry", m, "ref", 1, 1) == "1" and rl("hastry", m, "ref", 1, 2) == "0"
    assert rl("slot", m, "ref", 1, 1, 1) == "%d false - -" % w["idx"] and rl("chainended", m, "ref", 1, 1) == "0"
    exp_ledger.insert_row(started, dict(base, idx=n + 1, replaces=w["idx"], run_id=run_id(2), note_ok=False, status="INVALID_replay"))
    assert rl("slot", m, "ref", 1, 1, 1) == "%d false %d false" % (w["idx"], n + 1) and rl("chainended", m, "ref", 1, 1) == "1"
    assert rl("nextidx", m) == str(n + 2)
    assert rl("state", m, "ref", w["idx"]) == "%d %s 77 0" % (w["idx"], run_id(1)) and rl("state", m, "ref").endswith(" 0 1")


def test_a_second_try_is_its_own_slot_whose_first_row_replaces_a_first_try_row(started):
    m = started.manifest_path
    n = len(started.plan_rows())
    w = next(p for p in started.plan_rows() if p["role"] == "writer")
    base = dict(arm="ref", role="writer", chain=1, seq=1, status="ok", cost=0.1)
    exp_ledger.insert_row(started, dict(base, idx=w["idx"], run_id=run_id(1), note_ok=False))
    exp_ledger.insert_row(started, dict(base, idx=n + 1, replaces=w["idx"], run_id=run_id(2), note_ok=False))
    exp_ledger.insert_row(started, dict(base, idx=n + 2, chain_try=2, replaces=n + 1, run_id=run_id(3), note_ok=False))
    assert rl("slot", m, "ref", 1, 1, 1) == "%d false %d false" % (w["idx"], n + 1)
    assert rl("slot", m, "ref", 1, 1, 2) == "%d false - -" % (n + 2), "the try-2 row is its slot's original, not a replacement"
    exp_ledger.insert_row(started, dict(base, idx=n + 3, chain_try=2, replaces=n + 2, run_id=run_id(4), note_ok=False))
    assert rl("slot", m, "ref", 1, 1, 2) == "%d false %d false" % (n + 2, n + 3) and rl("chainended", m, "ref", 1, 2) == "1"


def test_endtick_reads_the_tick_through_run_counts(started, fake_bin):
    p = cli(RELAY_LIB, "endtick", started.manifest_path, run_id(3), bin=fake_bin({run_id(3): counts_for(3)}))
    assert (p.returncode, p.stdout.strip()) == (0, "2210"), p.stderr
    assert cli(RELAY_LIB, "endtick", started.manifest_path, run_id(4), bin=fake_bin({})).returncode == 2


def test_ledger_commands_need_an_experiment(tmp_path):
    for cmd in (["total"], ["state", "A"], ["hastry", "A", 1, 1], ["nextidx"], ["row"], ["endtick"]):
        for m in ("", str(tmp_path / "missing.toml")):
            p = cli(RELAY_LIB, cmd[0], m, *cmd[1:])
            assert p.returncode in (1, 2) and "experiment manifest" in p.stderr, (cmd, p.stderr)


def test_relay_lib_row_inserts_through_the_layer(started, fake_bin, tmp_path):
    run = tmp_path / "run"
    (run / "cycle").mkdir(parents=True)
    (run / "cycle" / "claude.json").write_text(json.dumps({"modelUsage": {"claude-haiku-5-5": {}}, "total_cost_usd": 0.5}))
    nb = tmp_path / "pre.jsonl"
    nb.write_text('{"a": 1}\n{"a": 2}\n')
    args = ["row", started.manifest_path, "plan_idx=3", "idx=3", "run_id=" + run_id(3), "arm=none", "run=%s" % run, "ingest_rc=0", "replay_rc=0", "trace_rc=0", "player=haiku",
            "binary_sha256=" + "ab" * 32, "launcher_sha256=" + "cd" * 32, "wall_start=2026-01-02T03:04:05Z", "wall_end=2026-01-02T03:05:05Z",
            "surface_sha256=" + "ef" * 32, "prompt_sha256=" + "12" * 32, "nb_name=a.jsonl", "nb_pre=%s" % nb]
    p = cli(RELAY_LIB, *args, bin=fake_bin({run_id(3): counts_for(3)}))
    assert p.returncode == 0, p.stderr
    row = json.loads(p.stdout)
    assert (row["status"], row["cost"], row["steps"]) == ("ok", 0.5, 40)
    assert row["model"] == "claude-haiku-5-5", "the model the child's result says ran, not the model the relay asked for (player=haiku)"
    assert row["nb_read"]["entries"] == 2 and len(row["nb_read"]["sha256"]) == 64 and row["surface_sha256"] == "ef" * 32 and row["prompt_sha256"] == "12" * 32
    assert exp_ledger.rows(started) == [row]
    assert cli(RELAY_LIB, *args[:2], "acts=40", *args[2:], bin=fake_bin({})).returncode == 2   # an old key is not silently dropped


def test_the_row_records_the_models_the_result_lists_and_none_when_it_lists_none(started, fake_bin, tmp_path):
    def row_with(claude, n):
        run = tmp_path / ("run%d" % n)
        (run / "cycle").mkdir(parents=True)
        if claude is not None:
            (run / "cycle" / "claude.json").write_text(claude)
        args = ["row", started.manifest_path, "plan_idx=%d" % n, "idx=%d" % n, "run_id=" + run_id(n), "arm=none", "run=%s" % run, "ingest_rc=0", "replay_rc=0", "trace_rc=0", "player=haiku"]
        p = cli(RELAY_LIB, *args, bin=fake_bin({run_id(n): counts_for(n)}))
        return p, (json.loads(p.stdout) if p.returncode == 0 else None)
    p, r = row_with(json.dumps({"modelUsage": {"claude-haiku-5-5": {}, "claude-haiku-4": {}}, "total_cost_usd": 0.5}), 3)
    assert r, p.stderr
    assert (r["model"], r["status"]) == ("claude-haiku-4,claude-haiku-5-5", "ok")
    p, r = row_with(json.dumps({"modelUsage": {"claude-haiku-5-5": {}, "claude-fable-5-2": {}}, "total_cost_usd": 0.5}), 4)
    assert (r["model"], r["status"]) == ("claude-fable-5-2,claude-haiku-5-5", "INVALID_model")
    p, r = row_with(json.dumps({"total_cost_usd": 0.5}), 5)   # no readable model: the existing unknown-model abort (relay.sh exits 3); the row says so and records no model
    assert (r["model"], r["status"]) == (None, "unknown_model")


def test_runconfig_adds_the_store_table_the_plan_row_asks_for(started, tmp_path):
    m = started.manifest_path
    cfg = tmp_path / "arm.toml"
    cfg.write_text('preset = "read"\n[memory]\nshown = 3\n')
    out = tmp_path / "run.toml"
    assert rl("runconfig", m, 1, cfg, out) == "40 120"   # the fixture's step budget, and 3 x it
    import tomllib
    t = tomllib.loads(out.read_text())
    assert t["preset"] == "read" and t["memory"] == {"shown": 3} and t["store"] == {"step_budget": 40, "turn_cap": 120, "transport": "mcp"}
    cfg.write_text('[store]\nstep_budget = 9\n')
    p = cli(RELAY_LIB, "runconfig", m, "1", str(cfg), str(out))
    assert p.returncode == 2 and "[store] table" in p.stderr


def test_runconfig_keeps_relative_paths_pointing_where_the_arm_config_does(started, tmp_path):
    """The run's copy lives in the relay's scratch folder, but the binary resolves `lexicon.file` and `memory.notebook` from the config's own folder: the copy names them absolutely."""
    import tomllib
    m, out = started.manifest_path, tmp_path / "run.toml"
    (tmp_path / "arms").mkdir()
    cfg = tmp_path / "arms" / "a.toml"
    cfg.write_text('# kept\npreset = "read"\n[lexicon]\nfile = "../g/runs/l.toml"\n[memory]\nnotebook = \'../g/runs/nb.jsonl\'\nshown = 3\n')
    rl("runconfig", m, 1, cfg, out)
    t = tomllib.loads(out.read_text())
    assert t["lexicon"]["file"] == str(tmp_path / "g/runs/l.toml") and t["memory"] == {"notebook": str(tmp_path / "g/runs/nb.jsonl"), "shown": 3} and t["preset"] == "read"
    cfg.write_text('[lexicon]\nfile = "../g/runs/l.toml"\nnote = "../g/runs/l.toml"\n')   # the same text twice: not rewritable without guessing
    p = cli(RELAY_LIB, "runconfig", m, "1", str(cfg), str(out))
    assert p.returncode == 2 and "cannot rewrite" in p.stderr


def test_the_daemon_timing_settings_flow_from_the_manifest_into_the_run_config(started, tmp_path):
    """Top level or per arm (the arm wins): the plan row carries them and `runconfig` writes them into [store], where the daemon reads them (src/settings.rs daemon_timing)."""
    import tomllib
    m = Path(started.manifest_path)
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\nstep_deadline_secs = 55\nrebuild_secs = 700\n", 1).replace('id = "ref"\n', 'id = "ref"\nrebuild_secs = 1500\n', 1))
    ex = experiment.load(m)
    rows = {r["arm"]: r for r in ex.plan_rows()}
    assert (rows["none"]["step_deadline_secs"], rows["none"]["rebuild_secs"], rows["ref"]["step_deadline_secs"], rows["ref"]["rebuild_secs"]) == (55, 700, 55, 1500)
    cfg = tmp_path / "arm.toml"
    cfg.write_text('preset = "read"\n')
    for arm, want in (("none", (55, 700)), ("ref", (55, 1500))):
        idx = next(r["idx"] for r in ex.plan_rows() if r["arm"] == arm and r["role"] == "reader")
        out = tmp_path / ("run-%s.toml" % arm)
        rl("runconfig", m, idx, cfg, out)
        t = tomllib.loads(out.read_text())["store"]
        assert (t["step_deadline_secs"], t["rebuild_secs"]) == want


def test_the_resume_settings_flow_from_the_manifest_into_the_run_config_and_the_ledger_row(started, tmp_path):
    """continue_until_budget / max_resumes: top level or per arm (the arm wins), written into [store]; absent from the plan (so the plan sha is unchanged) when the manifest does not set them."""
    import tomllib, exp_ledger
    m = Path(started.manifest_path)
    before = exp_ledger.plan_sha256(experiment.load(m).plan_rows())
    assert not any("max_resumes" in r or "continue_until_budget" in r for r in experiment.load(m).plan_rows())
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\ncontinue_until_budget = true\nmax_resumes = 4\n", 1).replace('id = "ref"\n', 'id = "ref"\nmax_resumes = 9\n', 1))
    ex = experiment.load(m)
    assert exp_ledger.plan_sha256(ex.plan_rows()) != before
    cfg = tmp_path / "arm.toml"
    cfg.write_text('preset = "read"\n')
    for arm, want in (("none", 4), ("ref", 9)):
        idx = next(r["idx"] for r in ex.plan_rows() if r["arm"] == arm and r["role"] == "reader")
        out = tmp_path / ("rs-%s.toml" % arm)
        rl("runconfig", m, idx, cfg, out)
        t = tomllib.loads(out.read_text())["store"]
        assert (t["continue_until_budget"], t["max_resumes"]) == (True, want)


def test_the_told_settings_flow_from_the_manifest_into_the_run_config_and_the_ledger_row(started, tmp_path):
    """told_placement / why / history_steps: top level or per arm (the arm wins), written into [store]; absent from the plan when the manifest does not set them."""
    import tomllib
    m = Path(started.manifest_path)
    assert not any({"told_placement", "why", "history_steps"} & set(r) for r in experiment.load(m).plan_rows())
    m.write_text(m.read_text().replace("seed_order = 7\n", 'seed_order = 7\ntold_placement = "system"\nwhy = true\nhistory_steps = 4\n', 1).replace('id = "ref"\n', 'id = "ref"\nhistory_steps = 9\ntold_placement = "every_turn"\n', 1))
    ex = experiment.load(m)
    cfg = tmp_path / "arm.toml"
    cfg.write_text('preset = "read"\n')
    for arm, want in (("none", ("system", True, 4)), ("ref", ("every_turn", True, 9))):
        idx = next(r["idx"] for r in ex.plan_rows() if r["arm"] == arm and r["role"] == "reader")
        out = tmp_path / ("tp-%s.toml" % arm)
        rl("runconfig", m, idx, cfg, out)
        t = tomllib.loads(out.read_text())["store"]
        assert (t["told_placement"], t["why"], t["history_steps"]) == want


@pytest.mark.parametrize("bad", ["max_resumes = 0\n", 'continue_until_budget = "yes"\n', "history_steps = 0\n", 'told_placement = "never"\n', 'why = "yes"\n'])
def test_bad_resume_settings_are_refused_at_load(started, bad):
    m = Path(started.manifest_path)
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\n" + bad, 1))
    with pytest.raises(experiment.ExperimentError):
        experiment.load(m)


def test_dirsha_is_a_sorted_walk_of_paths_and_bytes(tmp_path):
    import hashlib
    d = tmp_path / "p"
    (d / "sub").mkdir(parents=True)
    (d / "b").write_text("2")
    (d / "sub" / "a").write_text("1")
    (d / "__pycache__").mkdir()
    (d / "__pycache__" / "x").write_text("skipped")
    h = hashlib.sha256()
    for rel, data in (("b", b"2"), ("sub/a", b"1")):
        h.update(rel.encode() + b"\0" + data + b"\0")
    assert rl("dirsha", d) == h.hexdigest()
    (d / "b").write_text("3")
    assert rl("dirsha", d) != h.hexdigest()


def test_relay_lib_has_no_guessing_decoder():
    assert not hasattr(relay_lib, "val")


# ---- one helper for the run store, no plan.jsonl ----

def test_one_run_counts_helper():
    callers = [p.name for p in HERE.glob("*.py") if not p.name.startswith("test_") and '"run-counts"' in p.read_text()]
    assert callers == ["exp_runstore.py"]
    import exp_verify, exp_runstore
    assert exp_verify.run_counts is exp_runstore.run_counts


def test_plan_commands_leave_no_plan_file(started):
    m = Path(started.manifest_path)
    before = sorted(os.listdir(m.parent))
    for c in ("env", "plan", "tsv"):
        p = cli(EXPERIMENT, c, m)
        assert p.returncode == 0 and p.stdout, (c, p.stderr)
    assert sorted(os.listdir(m.parent)) == before and "plan.jsonl" not in before
    assert not list(m.parent.parent.rglob("plan.jsonl"))
    assert len(cli(EXPERIMENT, "tsv", m).stdout.splitlines()) == len(started.plan_rows())
    (m.parent / "plan.jsonl").write_text("garbage")   # an old file is ignored
    assert cli(EXPERIMENT, "tsv", m).returncode == 0 and "S_PLAN=" not in cli(EXPERIMENT, "env", m).stdout


def test_a_crash_while_building_the_row_keeps_the_cost(started, fake_bin, tmp_path):
    run = tmp_path / "run"
    (run / "cycle").mkdir(parents=True)
    (run / "cycle" / "claude.json").write_text(json.dumps({"modelUsage": {"claude-haiku-5-5": {}}, "total_cost_usd": 0.5}))
    args = ["row", started.manifest_path, "plan_idx=3", "idx=3", "run_id=" + run_id(3), "arm=none", "run=%s" % run, "ingest_rc=0", "replay_rc=0", "trace_rc=0", "player=haiku",
            "nb_name=a.jsonl", "nb_pre=%s" % (tmp_path / "missing.jsonl")]
    p = cli(RELAY_LIB, *args, bin=fake_bin({run_id(3): counts_for(3)}))
    assert p.returncode == 2 and "building the row failed" in p.stderr
    assert exp_ledger.rows(started) == [] and [r["row"]["cost"] for r in rejected(started)] == [0.5]
    assert float(cli(RELAY_LIB, "total", started.manifest_path).stdout) == 0.5


def test_a_row_without_a_numeric_cost_is_refused(started, fake_bin):
    bin = fake_bin({run_id(3): counts_for(3)})
    for bad in (dict(OK, cost=None), {k: v for k, v in OK.items() if k != "cost"}):
        p = cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps(bad), bin=bin)
        assert p.returncode == 2 and "cost is required" in p.stderr
    assert exp_ledger.rows(started) == []
    p = cli(EXPERIMENT, "row", started.manifest_path, stdin=json.dumps({"plan_idx": 2, "status": "INVALID_adapter", "cost": 0}), bin=bin)
    assert p.returncode == 0, p.stderr


def test_spend_and_verify_read_rejected_the_same_way(started):
    import exp_verify
    started.dir.mkdir(parents=True, exist_ok=True)
    os.mkfifo(started.dir / "rejected.jsonl")
    assert "not a regular file" in exp_verify._rejected(started)[2]
    with pytest.raises(ExperimentError, match="not a regular file"):
        exp_ledger.spend(started)


# ---- a session whose row was lost (relay.sh's exit trap and its next start) ----

def test_lost_puts_the_session_in_rejected_through_the_layers_reject_path(started, tmp_path):
    run = tmp_path / "run-x"
    (run / "cycle").mkdir(parents=True)
    (run / "cycle" / "claude.json").write_text(json.dumps({"session_id": "s", "total_cost_usd": 0.05, "modelUsage": {"haiku": {}}}))
    args = ("lost", started.manifest_path, "plan_idx=1", "idx=1", "run_id=" + run_id(1), "run=" + str(run), "why=test")
    assert cli(RELAY_LIB, "rejcount", started.manifest_path).stdout.strip() == "0"
    p = cli(RELAY_LIB, *args)
    assert p.returncode == 0, p.stderr
    (line,) = rejected(started)
    assert line["row"]["cost"] == 0.05 and line["row"]["run_id"] == run_id(1) and line["row"]["status"] == "lost_session" and "test" in line["error"]
    assert cli(RELAY_LIB, "rejcount", started.manifest_path).stdout.strip() == "1"
    assert float(cli(RELAY_LIB, "total", started.manifest_path).stdout) == 0.05
    # the note method's paid calls are in the line too (the harness's log), a call that never finished makes the cost unknown, and an unreadable child result leaves the cost out
    # (one run id per variant: a run id that already has a rejected line is not written again)
    import note_method
    def again(n):
        return ("lost", started.manifest_path, "plan_idx=1", "idx=1", "run_id=" + run_id(n), "run=" + str(run), "why=test")
    calls = note_method.calls_log(started, run_id(2), "note")
    calls.parent.mkdir(parents=True, exist_ok=True)
    calls.write_text(json.dumps({"kind": "ask", "pending": True}) + "\n" + json.dumps({"kind": "ask", "rc": 0, "total": 0.02, "models": ["haiku"], "started": True}) + "\n")
    assert cli(RELAY_LIB, *again(2)).returncode == 0
    assert rejected(started)[-1]["row"]["note_launched"] is True and rejected(started)[-1]["row"]["note_cost"] == 0.02
    calls = note_method.calls_log(started, run_id(3), "note")
    calls.write_text(json.dumps({"kind": "ask", "pending": True}) + "\n")
    cli(RELAY_LIB, *again(3))
    last = rejected(started)[-1]["row"]
    assert last["note_launched"] is True and "note_cost" not in last
    assert cli(RELAY_LIB, "total", started.manifest_path).returncode == 1, "an unpriced note call makes the spend unknown: fail closed"
    (run / "cycle" / "claude.json").write_text("not json")
    cli(RELAY_LIB, *again(4))
    assert "cost" not in rejected(started)[-1]["row"]


def test_lost_writes_nothing_for_a_run_that_already_has_a_ledger_row(started, tmp_path):
    """A signal that lands just after `row` inserted the row and before the relay cleared its in-session state: the session is on the books once (the row), not twice."""
    run = tmp_path / "run-x"
    (run / "cycle").mkdir(parents=True)
    (run / "cycle" / "claude.json").write_text(json.dumps({"session_id": "s", "total_cost_usd": 0.05, "modelUsage": {"haiku": {}}}))
    exp_ledger.insert_row(started, ledger_row(1, cost=0.5))
    p = cli(RELAY_LIB, "lost", started.manifest_path, "plan_idx=1", "idx=1", "run_id=" + run_id(1), "run=" + str(run), "why=test")
    assert p.returncode == 0 and p.stdout.strip() == "has-row", p.stderr
    assert rejected(started) == [] and float(cli(RELAY_LIB, "total", started.manifest_path).stdout) == 0.5
    p = cli(RELAY_LIB, "lost", started.manifest_path, "plan_idx=2", "idx=2", "run_id=" + run_id(2), "run=" + str(run), "why=test")   # another run id has no row: it is recorded
    assert p.returncode == 0 and p.stdout.strip() == "" and len(rejected(started)) == 1


def test_lost_writes_nothing_for_a_run_that_already_has_a_rejected_line(started, tmp_path):
    """A signal that lands between the layer's rejected line and the relay clearing its in-session flag: the session is on the books once (that line), not twice."""
    run = tmp_path / "run-x"
    (run / "cycle").mkdir(parents=True)
    (run / "cycle" / "claude.json").write_text(json.dumps({"session_id": "s", "total_cost_usd": 0.05, "modelUsage": {"haiku": {}}}))
    args = ("plan_idx=1", "idx=1", "run_id=" + run_id(1), "run=" + str(run), "why=test")
    assert cli(RELAY_LIB, "lost", started.manifest_path, *args).stdout.strip() == ""   # the first call records the session
    assert len(rejected(started)) == 1
    p = cli(RELAY_LIB, "lost", started.manifest_path, *args)   # the second finds a rejected line for the run id
    assert p.returncode == 0 and p.stdout.strip() == "has-row", p.stderr
    assert len(rejected(started)) == 1


def test_the_relay_lock_refuses_a_live_holder_and_is_free_when_it_dies(tmp_path):
    """`relay_lib lock FILE RELAY_PID`: held for as long as RELAY_PID lives; a second taker is refused naming the pid, and a taker after the first relay's death gets it."""
    import signal, subprocess, time
    lock = tmp_path / "relay.lock"
    owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    holder = subprocess.Popen([sys.executable, "-I", str(RELAY_LIB), "lock", str(lock), str(owner.pid)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().startswith("locked ")
    other = subprocess.run([sys.executable, "-I", str(RELAY_LIB), "lock", str(lock), "1"], capture_output=True, text=True, timeout=30)
    assert other.stdout.startswith("refused: another relay (pid %d)" % owner.pid), other.stdout
    holder.send_signal(signal.SIGTERM)   # a signal to the process group does not free the lock: only the relay's death (or SIGKILL) does
    time.sleep(0.5)
    assert holder.poll() is None
    owner.kill()
    owner.wait()
    third = subprocess.Popen([sys.executable, "-I", str(RELAY_LIB), "lock", str(lock), str(os.getpid())], stdout=subprocess.PIPE, text=True)
    assert third.stdout.readline().startswith("locked "), "the lock is free once the first relay is gone"
    third.kill()
    holder.kill()


def test_leftover_tells_a_launched_session_from_an_unlaunched_one_and_a_recorded_one(started, tmp_path):
    def mk(name, exp_dir, launched):
        d = tmp_path / name
        (d / "cycle").mkdir(parents=True)
        (d / "run.id").write_text(run_id(2) + "\n")
        (d / "cycle" / "relay.session").write_text("%s\n1\n1\n" % exp_dir)
        if launched:
            (d / "cycle" / "relay.launched").write_text("")
        return str(d)
    f = lambda d: cli(RELAY_LIB, "leftover", started.manifest_path, d).stdout.strip()
    assert f(mk("a", started.dir, True)) == "lost 1 1 " + run_id(2)
    assert f(mk("b", started.dir, False)) == "unlaunched 1 1 " + run_id(2)
    assert f(mk("c", tmp_path / "another-experiment", True)) == "skip"
    assert f(str(tmp_path)) == "skip", "a directory with no marker is not touched"
    exp_ledger.insert_row(started, ledger_row(1, run_id=run_id(2)))
    assert f(mk("d", started.dir, True)) == "recorded", "a run a ledger row holds is not a leftover"
