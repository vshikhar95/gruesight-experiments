"""Player choice from the manifest (design: [player] and [arm.player], one resolver `experiment.player_of`): the load-time refusals, the merge, the launch checks per connector, the model rule,
the row's player fields, the ledger field names, verify with two connectors, and the pins. The relay's own cases are test_relay.sh cases 13 and 14."""
import json, os, re, stat
from pathlib import Path

import pytest

import cycle_status, exp_gates, exp_ledger, exp_plumbing, exp_rehearsal, exp_row, exp_runstore, exp_verify, experiment, note_method, relay_lib
from conftest import cheap_freeze, make_world, plumbing_counts
from exp_db import ExperimentError
from test_gates import HEX, counts_for, good_rows, vstate

REPO = Path(__file__).resolve().parents[2]
CODEX = '[player]\nconnector = "codex-cli"\nmodel = "gpt-5"\nwall_secs = 600\n'
LOOP = '[player]\nconnector = "rig"\nprovider = "openrouter"\nmodel = "qwen/qwen3-coder:free"\n'
CHAIN = '[player]\nconnector = "langchain"\nprovider = "nvidia"\nmodel = "nvidia/some-model"\n'
LOCAL = '[player]\nconnector = "rig"\nprovider = "local"\nmodel = "llama3.2"\n'


@pytest.fixture(autouse=True)
def home(tmp_path_factory, monkeypatch):
    """The operator's own login and keys are what the launch checks look at: never this machine's."""
    h = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("RELAY_CHILD", raising=False)
    return h


def world(tmp_path, top="", none="", ref=""):
    """The fixture world with a top-level `[player]` table (`top`, before [guards]) and `[arm.player]` tables for its two arms (`none`, `ref`: the table's lines, without the header)."""
    m = make_world(tmp_path)
    t = m.read_text().replace("[guards]", top + "[guards]", 1)
    if none:
        t = t.replace('readers = 2\n[[arm]]', "readers = 2\n[arm.player]\n" + none + "[[arm]]", 1)
    if ref:
        t = t.replace('writer_config = "arms/learn.toml"\n', 'writer_config = "arms/learn.toml"\n[arm.player]\n' + ref, 1)
    m.write_text(t)
    return m


# ---- the refusals at load ----

@pytest.mark.parametrize("top,none,ref,why", [
    ('[player]\nconnector = "gpt"\n', "", "", "connector must be one of"),
    ('[player]\nspeed = 1\n', "", "", "unknown key"),
    ('[player]\nconnector = "codex-cli"\nwall_secs = 60\n', "", "", "player model is required"),
    ('[player]\nconnector = "codex-cli"\nmodel = "gpt-5"\n', "", "", "wall_secs is required"),
    ('[player]\nwall_secs = 60\n', "", "", "wall_secs is required .* refused for the others"),
    ('[player]\nconnector = "codex-cli"\nmodel = "gpt-5"\nwall_secs = 0\n', "", "", "wall_secs"),
    ('[player]\nconnector = "rig"\nmodel = "x:free"\n', "", "", "needs a player provider"),
    ('[player]\nconnector = "rig"\nmodel = "x"\nprovider = "gemini"\n', "", "", "report no cost"),
    ('[player]\nconnector = "rig"\nmodel = "x"\nprovider = "anthropic"\n', "", "", "report no cost"),
    ('[player]\nconnector = "rig"\nmodel = "x"\nprovider = "openai-responses"\n', "", "", "report no cost"),
    ('[player]\nprovider = "local"\n', "", "", "provider is for connectors rig and langchain only"),
    ('[player]\nbase_url = "http://x"\n', "", "", "base_url is for connectors rig and langchain only"),
    ('[player]\napi_key_env = "DEEPSEEK_API_KEY"\n', "", "", "api_key_env is for connectors rig and langchain only"),
    ('[player]\nconnector = "codex-cli"\nmodel = "g"\nwall_secs = 5\nallow_paid = true\n', "", "", "allow_paid is for connectors rig and langchain only"),
    ('[player]\nconnector = "langchain"\nmodel = "x"\n', "", "", "langchain needs a player provider"),
    ('[player]\nconnector = "langchain"\nprovider = "openrouter"\nmodel = "x"\n', "", "", "not a `:free` model"),
    ('[player]\nconnector = "rig"\nprovider = "openai-chat"\nmodel = "deepseek-chat"\nbase_url = "https://api.deepseek.com/v1"\n', "", "", "requires api_key_env"),
    ('[player]\nconnector = "rig"\nprovider = "nvidia"\nmodel = "x"\nbase_url = "https://other.example/v1"\napi_key_env = "OPENAI_API_KEY"\n', "", "", "hosted trial endpoint"),
    ('[player]\nconnector = "rig"\nprovider = "local"\nmodel = "x"\nbase_url = "https://api.deepseek.com/v1"\n', "", "", "loopback host"),
    ('[player]\nconnector = "rig"\nprovider = "local"\nmodel = "x"\napi_key_env = "DEEPSEEK_API_KEY"\n', "", "", "not allowed for provider local"),
    ('[player]\nconnector = "rig"\nprovider = "openai-chat"\nmodel = "x"\nmax_tokens = 0\n', "", "", "max_tokens must be at least 1"),
    ('[player]\nconnector = "codex-cli"\nmodel = "g"\nwall_secs = 5\nmax_tokens = 1000\n', "", "", "max_tokens is for connectors rig and langchain only"),
    ('[player]\nconnector = "rig"\nprovider = "openai-chat"\nmodel = "x"\napi_key_env = "gsk_FAKE"\n', "", "", "safe uppercase env var name"),
    ('[player]\nconnector = "rig"\nprovider = "local"\nmodel = "x"\nbase_url = "https://openrouter.ai/api/v1"\n', "", "", "use provider = \"openrouter\""),
    ("why = true\n" + CHAIN, "", "", "why = true is for connector rig only"),
    ('told_placement = "system"\n' + CHAIN, "", "", "told_placement = \"system\" is for connector rig only"),
    (LOCAL + 'base_url = "ftp://localhost/v1"\n', "", "", "http\\(s\\) URL"),
    (LOCAL + 'base_url = "localhost:11434"\n', "", "", "http\\(s\\) URL"),
    (LOCAL + "allow_paid = true\n", "", "", "openrouter only"),
    ('[player]\nconnector = "rig"\nprovider = "openrouter"\nmodel = "qwen/qwen3-coder"\n', "", "", "not a `:free` model"),
    ('[player]\nconnector = "rig"\nprovider = "openrouter"\nmodel = "x:free"\nallow_paid = true\n', "", "", "paid \\(non-`:free`\\) models only"),
    (LOOP, 'connector = "claude-cli"\n', "", "provider is for connectors rig and langchain only"),   # the arm inherits the table's provider: a mixed experiment names every key per arm
])
def test_a_player_table_the_relay_could_not_run_is_refused_at_load(tmp_path, top, none, ref, why):
    with pytest.raises(ExperimentError, match=why):
        experiment.load(world(tmp_path, top, none, ref))


def test_allow_paid_needs_a_cost_cap(tmp_path):
    m = world(tmp_path, '[player]\nconnector = "rig"\nprovider = "openrouter"\nmodel = "qwen/qwen3-coder"\nallow_paid = true\n')
    m.write_text(m.read_text().replace("session_ceiling_usd = 0.2", "session_ceiling_usd = 0.0"))
    with pytest.raises(ExperimentError, match="session_ceiling_usd > 0"):
        experiment.load(m)
    m.write_text(m.read_text().replace("session_ceiling_usd = 0.0", "session_ceiling_usd = 0.2"))
    assert experiment.player_of(experiment.load(m), "none")["allow_paid"] is True


def test_mixed_transports_across_arms_are_refused(tmp_path):
    m = world(tmp_path, "", "", 'connector = "rig"\nprovider = "local"\nmodel = "llama3.2"\n')
    with pytest.raises(ExperimentError, match="mix transports.*two experiments"):
        experiment.load(m)
    world(tmp_path, "", 'connector = "codex-cli"\nmodel = "gpt-5"\nwall_secs = 60\n', "")   # claude-cli and codex-cli share the mcp transport
    experiment.load(tmp_path / "st" / "experiment.toml")


def test_a_note_method_needs_a_player_that_can_make_its_calls(tmp_path, monkeypatch):
    m = make_world(tmp_path)
    plain = m.read_text()
    t = m.read_text().replace('writer_config = "arms/learn.toml"\n', 'writer_config = "arms/learn.toml"\nnote_method = "reflection"\n[arm.player]\nconnector = "codex-cli"\nmodel = "g"\nwall_secs = 5\n', 1)
    m.write_text(t)
    experiment.load(m)
    monkeypatch.setitem(experiment.CONNECTORS, "codex-cli", {**experiment.CONNECTORS["codex-cli"], "calls": ("ask",)})   # every connector of today can do both
    with pytest.raises(ExperimentError, match="needs a player that can continue its session after the run, and connector codex-cli cannot"):
        experiment.load(m)
    m.write_text(plain.replace('writer_config = "arms/learn.toml"\n', 'writer_config = "arms/learn.toml"\nnote_method = "reflection"\n' + CHAIN.replace("[player]", "[arm.player]"), 1).replace("[guards]", "[guards]\nreflect_ceiling_usd = 0.1", 1))
    exp = experiment.load(m)
    assert note_method.guard_problems(exp.m) == [], "a declaration without a model takes the arm's own player model"


# ---- the resolver ----

def test_no_table_means_claude_cli_with_the_guards_model(tmp_path):
    p = experiment.player_of(experiment.load(make_world(tmp_path)), "ref")
    assert p == {"connector": "claude-cli", "calls": ("ask", "resume"), "model": "haiku", "provider": "anthropic", "base_url": None, "max_tokens": None, "allow_paid": False, "wall_secs": None, "transport": "mcp",
                 "launcher": "players/claude-mcp/run-child.sh", "launcher_dir": "players/claude-mcp", "cost_basis": "reported", "key_env": None}


def test_the_arm_table_wins_key_by_key(tmp_path):
    exp = experiment.load(world(tmp_path, LOOP + 'base_url = "https://openrouter.example/api/v1"\n', "", 'model = "other/model:free"\n'))
    a, b = experiment.player_of(exp, "none"), experiment.player_of(exp, "ref")
    assert (a["model"], b["model"]) == ("qwen/qwen3-coder:free", "other/model:free")
    for p in (a, b):   # everything else is the top table's
        assert (p["connector"], p["provider"], p["base_url"], p["transport"], p["launcher_dir"], p["cost_basis"], p["key_env"]) == (
            "rig", "openrouter", "https://openrouter.example/api/v1", "tool_loop", "players/rig", "reported", "OPENROUTER_API_KEY")


def test_each_connector_resolves_its_provider_basis_and_launcher(tmp_path):
    c = experiment.player_of(experiment.load(world(tmp_path, CODEX)), "none")
    assert (c["provider"], c["cost_basis"], c["transport"], c["launcher"], c["wall_secs"], c["key_env"]) == ("openai", "subscription", "mcp", "players/codex/relay-child.sh", 600, None)
    loc = experiment.player_of(experiment.load(world(tmp_path, LOCAL)), "none")
    assert (loc["provider"], loc["cost_basis"], loc["base_url"], loc["key_env"], loc["transport"]) == ("local", "local", "http://localhost:11434/v1", None, "tool_loop")
    nv = experiment.player_of(experiment.load(world(tmp_path / "nv", '[player]\nconnector = "rig"\nprovider = "nvidia"\nmodel = "meta/llama-3.3-70b-instruct"\n')), "none")
    assert (nv["provider"], nv["cost_basis"], nv["key_env"], nv["transport"], nv["launcher_dir"]) == ("nvidia", "trial", "NVIDIA_API_KEY", "tool_loop", "players/rig")
    ds = experiment.player_of(experiment.load(world(tmp_path / "ds", '[player]\nconnector = "rig"\nprovider = "openai-chat"\nmodel = "deepseek-chat"\nbase_url = "https://api.deepseek.com/v1"\napi_key_env = "DEEPSEEK_API_KEY"\n')), "none")
    assert (ds["provider"], ds["cost_basis"], ds["key_env"], ds["base_url"], ds["max_tokens"]) == ("openai-chat", "reported", "DEEPSEEK_API_KEY", "https://api.deepseek.com/v1", None)
    ds_tok = experiment.player_of(experiment.load(world(tmp_path / "ds_tok", '[player]\nconnector = "rig"\nprovider = "openai-chat"\nmodel = "deepseek-chat"\nbase_url = "https://api.deepseek.com/v1"\napi_key_env = "DEEPSEEK_API_KEY"\nmax_tokens = 25000\n')), "none")
    assert (ds_tok["provider"], ds_tok["cost_basis"], ds_tok["key_env"], ds_tok["max_tokens"]) == ("openai-chat", "unreported", "DEEPSEEK_API_KEY", 25000)
    chain = experiment.player_of(experiment.load(world(tmp_path / "chain", CHAIN)), "ref")
    assert (chain["provider"], chain["cost_basis"], chain["key_env"], chain["transport"], chain["launcher_dir"]) == ("nvidia", "trial", "NVIDIA_API_KEY", "mcp", "players/langchain")
    paid = experiment.player_of(experiment.load(world(tmp_path, '[player]\nconnector = "rig"\nprovider = "openrouter"\nmodel = "deepseek/deepseek-chat"\nallow_paid = true\n')), "ref")
    assert paid["allow_paid"] is True and paid["cost_basis"] == "reported"


def test_a_claude_arm_may_play_another_model_than_the_guards(tmp_path):
    exp = experiment.load(world(tmp_path, "", 'model = "sonnet"\n'))
    assert [experiment.player_of(exp, a)["model"] for a in ("none", "ref")] == ["sonnet", "haiku"]


def test_the_player_tables_do_not_change_the_plan(tmp_path):
    """The player keys stay out of plan rows: plan_sha256 of a frozen experiment is not touched by them."""
    plain = experiment.load(make_world(tmp_path / "a")).plan_rows()
    with_player = experiment.load(world(tmp_path / "b", CODEX)).plan_rows()
    strip = lambda rows: [{k: v for k, v in r.items() if k != "manifest_sha256"} for r in rows]
    assert strip(plain) == strip(with_player)


# ---- the model rule ----

@pytest.mark.parametrize("want,got,connector,ok", [
    ("haiku", "claude-haiku-5-5", "claude-cli", True),                  # the legacy substring rule
    ("sonnet", "claude-haiku-5-5", "claude-cli", False),
    ("qwen/qwen3-coder:free", "qwen/qwen3-coder", "rig", True),   # OpenRouter echoes the id without :free
    ("qwen/qwen3-coder:free", "qwen/qwen3-coder:free", "rig", True),
    ("qwen/qwen3-coder", "qwen/qwen3-coder-flash", "rig", False),
    ("llama3.2", "llama3.2:latest", "rig", True),
    ("llama3.2:latest", "llama3.2", "rig", True),
    ("llama3.2", "llama3.2-vision", "rig", False),                # not a substring match
    ("llama3.2", "llama3.2-vision:latest", "rig", False),
    ("llama3.2:3b", "llama3.2:1b", "rig", False),
    ("GPT-5", "gpt-5", "codex-cli", True),
    ("gpt-5", "gpt-5-codex", "codex-cli", False),
    ("", "anything", "rig", False),                               # the want must not be empty
    ("", "anything", "claude-cli", False),
    ("x", None, "rig", False),
])
def test_the_one_model_rule(want, got, connector, ok):
    assert cycle_status.model_matches(want, got, connector) is ok
    assert exp_verify.model_ok(want, got, connector) is ok
    assert cycle_status.status_of([got], want, connector=connector) == ("ok" if ok else "unknown_model" if got is None else "INVALID_model")


def test_relay_modelcheck_uses_the_rule(tmp_path):
    f = tmp_path / "claude.json"
    f.write_text(json.dumps({"modelUsage": {"llama3.2:latest": {}}}))
    assert relay_lib.main(["modelcheck", str(f), "llama3.2", "rig"]) == 0
    assert relay_lib.main(["modelcheck", str(f), "llama3.2-vision", "rig"]) == 1
    assert relay_lib.main(["modelcheck", str(f), "llama", "claude-cli"]) == 0   # the substring rule only for claude-cli
    f.write_text("{}")
    assert relay_lib.main(["modelcheck", str(f), "x", "rig"]) == 0 and relay_lib.main(["modelcheck", str(f), "x", "rig", "strict"]) == 1


# ---- the launch checks per connector ----

@pytest.fixture
def play_bin(tmp_path, monkeypatch):
    """A binary whose `play --help` lists the flags the rig launcher passes."""
    b = tmp_path / "bin" / "gruesight"
    b.parent.mkdir()
    b.write_text("#!/bin/sh\necho '--provider --model --max-turns --max-acts --max-cost-usd --max-tokens --base-url --api-key-env --allow-paid --allow-unknown-cost --resume --ask --record'\n")
    b.chmod(b.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("GRUESIGHT_BIN", str(b))
    monkeypatch.delenv("RELAY_CHILD", raising=False)
    return b


def loaded(tmp_path, top="", none="", ref=""):
    return experiment.load(world(tmp_path, top, none, ref))


def test_a_claude_manifest_passes_the_launch_checks(tmp_path, play_bin):
    assert exp_gates.launch_problems(loaded(tmp_path)) == []


def test_codex_needs_its_login_and_a_launcher_that_passes_the_model(tmp_path, play_bin, monkeypatch):
    exp = loaded(tmp_path, CODEX)
    assert any("auth.json" in p for p in exp_gates.launch_problems(exp)), "the workspace fixture's HOME has no ~/.codex"
    (Path(os.environ["HOME"]) / ".codex").mkdir(parents=True)
    (Path(os.environ["HOME"]) / ".codex" / "auth.json").write_text("")
    assert any("auth.json" in p for p in exp_gates.launch_problems(exp)), "an empty login is no login"
    (Path(os.environ["HOME"]) / ".codex" / "auth.json").write_text("{}")
    assert exp_gates.launch_problems(exp) == []
    monkeypatch.setenv("RELAY_CHILD", "/stub")   # a test's stub replaces the launcher: the operator's own login is not asked for
    (Path(os.environ["HOME"]) / ".codex" / "auth.json").unlink()
    assert exp_gates.launch_problems(exp) == []


def bad_repo(tmp_path, monkeypatch, folder, name, text):
    root = tmp_path / "bad-repo"
    (root / folder).mkdir(parents=True)
    (root / folder / name).write_text(text)
    (root / folder / name).chmod(0o755)
    monkeypatch.setattr(exp_gates, "REPO_ROOT", str(root))


def test_a_codex_launcher_that_does_not_pass_the_model_is_refused(tmp_path, play_bin, monkeypatch):
    (Path(os.environ["HOME"]) / ".codex").mkdir(parents=True)
    (Path(os.environ["HOME"]) / ".codex" / "auth.json").write_text("{}")
    exp = loaded(tmp_path, CODEX)
    bad_repo(tmp_path, monkeypatch, "players/codex", "relay-child.sh", "#!/bin/sh\nexec codex exec -m wrong\n")
    got = exp_gates.launch_problems(exp)
    assert any("does not pass -m gpt-5" in p for p in got) and any("no GRUESIGHT_MODEL" in p for p in got), got


@pytest.mark.parametrize("top", [
    LOCAL,
    LOOP,
    '[player]\nconnector = "rig"\nprovider = "nvidia"\nmodel = "meta/llama-3.3-70b-instruct"\n',
    '[player]\nconnector = "rig"\nprovider = "openai-chat"\nmodel = "deepseek-chat"\nbase_url = "https://api.deepseek.com/v1"\napi_key_env = "DEEPSEEK_API_KEY"\nmax_tokens = 5000\n',
])
def test_a_rig_launcher_is_probed_with_a_fake_play(tmp_path, play_bin, monkeypatch, top):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("NVIDIA_API_KEY", "k")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    exp = loaded(tmp_path, top)
    assert exp_gates.launch_problems(exp) == []
    bad_repo(tmp_path, monkeypatch, "players/rig", "run-child.sh", '#!/bin/sh\nexec "$GRUESIGHT_BIN" play --provider x --model y\n')
    assert any("does not call `play --provider" in p for p in exp_gates.launch_problems(exp))


def test_a_langchain_launcher_is_probed_and_needs_its_environment(tmp_path, play_bin, monkeypatch):
    exp = loaded(tmp_path, CHAIN)
    monkeypatch.setattr(exp_gates, "_langchain_problems", lambda: ["no environment"])
    assert exp_gates.launch_problems(exp)[0] == "no environment" and "NVIDIA_API_KEY is not set" in exp_gates.launch_problems(exp)[1]
    monkeypatch.setattr(exp_gates, "_langchain_problems", lambda: [])
    monkeypatch.setenv("NVIDIA_API_KEY", "k")
    assert exp_gates.launch_problems(exp) == [], "`play --help` is not asked for: the built-in loop is not used"
    monkeypatch.undo()
    bad_repo(tmp_path, monkeypatch, "players/langchain", "run-child.sh", '#!/bin/sh\nexec "$GRUESIGHT_LANGCHAIN_PYTHON" play.py --model wrong\n')
    got = exp_gates.launch_problems(exp)
    assert any("the langchain launcher does not call" in p for p in got) and any("make langchain" in p for p in got), got


def test_the_openrouter_key_and_the_play_flags_are_checked_in_the_operators_environment(tmp_path, play_bin, monkeypatch):
    exp = loaded(tmp_path, LOOP)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert any("OPENROUTER_API_KEY is not set" in p for p in exp_gates.launch_problems(exp))
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert any("OPENROUTER_API_KEY is not set" in p for p in exp_gates.launch_problems(exp))
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    play_bin.write_text("#!/bin/sh\necho '--provider --model'\n")   # an old binary: no --allow-paid, no --max-cost-usd
    assert any("has no flag --max-cost-usd" in p for p in exp_gates.launch_problems(exp))
    assert not any("OPENROUTER" in p for p in exp_gates.launch_problems(loaded(tmp_path / "l", LOCAL))), "local has no key"
    monkeypatch.setenv("RELAY_CHILD", "/stub")
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert exp_gates.launch_problems(exp) == [], "a test's stub replaces the launcher: no key, no play flags"


# ---- pins ----

def test_the_pinned_dirs_follow_the_connectors_the_arms_use(tmp_path):
    dirs = lambda exp: [d for _, d in exp_gates.pinned_dirs(exp)]
    assert exp_gates.pinned_dirs(experiment.load(make_world(tmp_path / "a"))) == exp_gates.PINNED_DIRS, "claude-only: the pin set of before"
    assert dirs(loaded(tmp_path / "b", "", 'connector = "codex-cli"\nmodel = "g"\nwall_secs = 5\n'))[-1] == "players/codex" and "players/claude-mcp" in dirs(loaded(tmp_path / "c", CODEX))
    assert dirs(loaded(tmp_path / "d", LOOP)).count("players/rig") == 1 and "players/claude-mcp" in dirs(loaded(tmp_path / "d", LOOP)), "claude-mcp is pinned whatever the arms use"


def test_the_launcher_sha_is_one_value_per_experiment(tmp_path, capsys):
    sha = lambda m: (relay_lib.main(["launchersha", str(m)]), capsys.readouterr().out.strip())[1]
    claude = sha(make_world(tmp_path / "a"))
    assert claude == relay_lib.dirsha(REPO / "players" / "claude-mcp"), "claude-only: unchanged"
    mixed = sha(world(tmp_path / "b", "", 'connector = "codex-cli"\nmodel = "g"\nwall_secs = 5\n'))
    assert re.fullmatch("[0-9a-f]{64}", mixed) and mixed != claude and mixed == sha(tmp_path / "b" / "st" / "experiment.toml")
    assert sha(world(tmp_path / "c", LOOP)) not in (claude, mixed)


def test_player_prints_the_shell_assignments_for_the_relay(tmp_path, capsys):
    m = world(tmp_path, LOOP, "", 'model = "other/model:free"\n')
    assert relay_lib.main(["player", str(m), "ref"]) == 0
    got = dict(l.split("=", 1) for l in capsys.readouterr().out.splitlines())
    assert got == {"P_CONNECTOR": "rig", "P_MODEL": "other/model:free", "P_PROVIDER": "openrouter", "P_BASEURL": "''", "P_MAXTOKENS": "''", "P_ALLOWPAID": "''", "P_WALL": "''", "P_PTRANSPORT": "api",
                   "P_LAUNCHER": str(REPO / "players/rig/run-child.sh"), "P_KEYENV": "OPENROUTER_API_KEY"}
    assert relay_lib.main(["player", str(make_world(tmp_path / "x")), "none"]) == 0 and "P_PTRANSPORT=mcp" in capsys.readouterr().out


def test_the_run_config_carries_the_connectors_transport(tmp_path):
    for top, want in (("", "mcp"), (CODEX, "mcp"), (CHAIN, "mcp"), (LOOP, "tool_loop")):
        m = world(tmp_path / want / str(len(top)), top)
        out = tmp_path / "run.toml"
        assert relay_lib.main(["runconfig", str(m), "1", str(m.parent / "arms" / "read.toml"), str(out)]) == 0
        import tomllib
        assert tomllib.loads(out.read_text())["store"]["transport"] == want


def test_a_codex_rows_resume_settings_reach_the_run_config(tmp_path):
    m = world(tmp_path, CODEX)
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\ncontinue_until_budget = true\nmax_resumes = 6\n", 1))
    out = tmp_path / "run.toml"
    assert relay_lib.main(["runconfig", str(m), "1", str(m.parent / "arms" / "read.toml"), str(out)]) == 0
    import tomllib
    store = tomllib.loads(out.read_text())["store"]
    assert (store["transport"], store["continue_until_budget"], store["max_resumes"]) == ("mcp", True, 6)


# ---- the plumbing twin and the rehearsal's shape ----

def test_twin_manifest_keeps_the_player_tables(tmp_path):
    m = world(tmp_path, "", 'connector = "codex-cli"\nmodel = "gpt-5"\nwall_secs = 60\n', "")
    real = experiment.load(m)
    text = exp_plumbing.twin_manifest(real, {"L": "/x"})
    import tomllib
    t = tomllib.loads(text)
    assert t["arm"][0]["player"] == {"connector": "codex-cli", "model": "gpt-5", "wall_secs": 60} and "player" not in t["arm"][1] and "player" not in t
    top = experiment.load(world(tmp_path / "t", LOOP))
    assert tomllib.loads(exp_plumbing.twin_manifest(top, {"L": "/x"}))["player"] == top.m["player"]
    # the twin's plan shape is the real one's, resolved player included, and a player change is a different shape
    assert exp_rehearsal.plan_shape(real) != exp_rehearsal.plan_shape(experiment.load(make_world(tmp_path / "plain")))
    assert exp_rehearsal.plan_shape(top) != exp_rehearsal.plan_shape(experiment.load(world(tmp_path / "u", LOOP.replace("qwen/qwen3-coder:free", "other/m:free"))))


def test_the_twins_repository_copies_the_pinned_player_folders(tmp_path):
    exp = experiment.load(world(tmp_path / "w", "", 'connector = "codex-cli"\nmodel = "gpt-5"\nwall_secs = 60\n', ""))
    dst = tmp_path / "dst"
    dst.mkdir()
    exp_plumbing._copy_repo(REPO, dst, exp)
    assert (dst / "players/claude-mcp/run-child.sh").is_file() and (dst / "players/codex/relay-child.sh").is_file() and not (dst / "players/rig").exists()


# ---- the row's player fields ----

def player_exp(new_exp, top="", none="", ref="", name="t1"):
    """A started experiment of the fixture world with the given player tables, frozen cheaply."""
    e = new_exp(name)
    m = Path(e.manifest_path)
    t = m.read_text().replace("[guards]", top + "[guards]", 1)
    if none:
        t = t.replace('readers = 2\n[[arm]]', "readers = 2\n[arm.player]\n" + none + "[[arm]]", 1)
    if ref:
        t = t.replace('writer_config = "arms/learn.toml"\n', 'writer_config = "arms/learn.toml"\n[arm.player]\n' + ref, 1)
    m.write_text(t)
    e = experiment.load(m)
    cheap_freeze(e)
    exp_ledger.start(e)
    return e


MIXED = ("", 'connector = "codex-cli"\nmodel = "gpt-5"\nwall_secs = 60\n', "")   # arm none plays through Codex, arm ref through Claude (the default)


def player_rows(exp, **kw):
    rows = good_rows(exp)
    for r in rows:
        p = experiment.player_of(exp, r["arm"])
        r.update(connector=p["connector"], provider=p["provider"], player_model=p["model"], cost_basis=p["cost_basis"], model=p["model"], **kw)
    return rows


def verify(exp, rows, bin):
    return exp_verify._verify(exp, vstate(exp, rows), "", 60, lambda b, run_id, t: counts_for(int(run_id, 16)))


def checks(v):
    return sorted((f.check, f.idx) for f in v.blocking)


def test_build_row_stamps_who_played_and_the_effective_settings(new_exp, fake_bin):
    exp = player_exp(new_exp, *MIXED)
    codex_idx = next(p["idx"] for p in exp.plan_rows() if p["arm"] == "none")
    claude_idx = next(p["idx"] for p in exp.plan_rows() if p["arm"] == "ref")
    given = lambda i: {"plan_idx": i, "run_id": "%032x" % i, "status": "ok", "cost": 0, "model": "gpt-5"}
    bin = fake_bin({"%032x" % codex_idx: counts_for(codex_idx), "%032x" % claude_idx: dict(counts_for(claude_idx), budget_shown="start", claims_told=True, note_limit=250, turn_cap=120)})
    a = exp_row.build_row(exp, given(codex_idx), bin)
    assert (a["connector"], a["provider"], a["player_model"], a["cost_basis"], a["preset"]) == ("codex-cli", "openai", "gpt-5", "subscription", "read")
    assert (a["step_deadline_secs"], a["rebuild_secs"]) == (300, 600) and not {"budget_shown", "claims_told", "note_limit", "turn_cap"} & set(a), "an old binary prints none of the four: omitted"
    b = exp_row.build_row(exp, given(claude_idx), bin)
    assert (b["connector"], b["provider"], b["player_model"], b["cost_basis"], b["preset"]) == ("claude-cli", "anthropic", "haiku", "reported", "learn" if b["role"] == "writer" else "read")
    assert (b["budget_shown"], b["claims_told"], b["note_limit"], b["turn_cap"]) == ("start", True, 250, 120), "the run row's effective values, whatever the manifest says"
    for k in ("connector", "provider", "player_model", "cost_basis", "preset", "budget_shown", "turn_cap", "step_deadline_secs", "rebuild_secs"):
        with pytest.raises(ExperimentError, match="derived"):
            exp_row.build_row(exp, dict(given(codex_idx), **{k: "x"}), bin)
    for k, v in (("tokens_in", 5), ("tokens_out", 7), ("run_config_sha256", HEX)):
        assert exp_row.build_row(exp, dict(given(codex_idx), **{k: v}), bin)[k] == v   # what only the caller knows


def test_the_plan_value_wins_for_the_two_settings_the_run_row_lacks(new_exp, fake_bin):
    exp = player_exp(new_exp)
    m = Path(exp.manifest_path)
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\nstep_deadline_secs = 77\n", 1))
    exp = experiment.load(m)
    cheap_freeze(exp)
    row = exp_row.build_row(exp, {"plan_idx": 1, "run_id": "%032x" % 1, "status": "ok", "cost": 0, "model": "haiku"}, fake_bin({"%032x" % 1: counts_for(1)}))
    assert (row["step_deadline_secs"], row["rebuild_secs"]) == (77, 600)
    assert "max_resumes" not in row and "continue_until_budget" not in row   # not set in the manifest: not stamped
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\ncontinue_until_budget = true\nmax_resumes = 6\n", 1))
    exp = experiment.load(m)
    cheap_freeze(exp)
    row = exp_row.build_row(exp, {"plan_idx": 1, "run_id": "%032x" % 1, "status": "ok", "cost": 0, "model": "haiku"}, fake_bin({"%032x" % 1: counts_for(1)}))
    assert (row["continue_until_budget"], row["max_resumes"]) == (True, 6)
    m.write_text(m.read_text().replace("seed_order = 7\n", 'seed_order = 7\ntold_placement = "system"\nwhy = true\nhistory_steps = 3\n', 1))
    exp = experiment.load(m)
    cheap_freeze(exp)
    row = exp_row.build_row(exp, {"plan_idx": 1, "run_id": "%032x" % 1, "status": "ok", "cost": 0, "model": "haiku"}, fake_bin({"%032x" % 1: counts_for(1)}))
    assert (row["told_placement"], row["why"], row["history_steps"]) == ("system", True, 3)


# ---- verify with two connectors ----

def test_a_claude_and_codex_manifest_verifies_with_one_launcher_sha(new_exp):
    exp = player_exp(new_exp, *MIXED)
    rows = player_rows(exp)
    assert {r["connector"] for r in rows} == {"claude-cli", "codex-cli"} and len({r["launcher_sha256"] for r in rows}) == 1
    assert verify(exp, rows, None).complete


def test_verify_wants_the_player_model_on_every_row_of_a_manifest_with_a_player_table(new_exp):
    exp = player_exp(new_exp, *MIXED)
    rows = player_rows(exp)
    del rows[0]["player_model"]
    assert ("pins", rows[0]["idx"]) in checks(verify(exp, rows, None))
    legacy = player_exp(new_exp, name="legacy")   # no player table: a row without player_model falls back to guards.model
    assert verify(legacy, good_rows(legacy), None).complete


def test_verify_takes_the_want_from_the_rows_player_model(new_exp):
    exp = player_exp(new_exp, *MIXED)
    rows = player_rows(exp)
    codex = next(r for r in rows if r["connector"] == "codex-cli")
    codex["model"] = "gpt-5-codex"   # the model that ran is not the model asked for: equality, not substring
    assert checks(verify(exp, rows, None)) == [("pins", codex["idx"])]
    codex["model"] = "GPT-5"
    assert verify(exp, rows, None).complete


def test_verify_wants_one_connector_provider_and_model_per_arm(new_exp):
    exp = player_exp(new_exp, *MIXED)
    for k, v in (("connector", "rig"), ("provider", "openrouter"), ("player_model", "gpt-5.1")):
        rows = player_rows(exp)
        next(r for r in rows if r["arm"] == "ref")[k] = v
        found = [f for f in verify(exp, rows, None).blocking if f.check == "uniformity"]
        assert len(found) == 1 and "arm ref mixes %s" % k in found[0].message, (k, found)


def test_two_launcher_shas_in_one_experiment_are_refused(new_exp):
    exp = player_exp(new_exp, *MIXED)
    rows = player_rows(exp)
    rows[0]["launcher_sha256"] = "cd" * 32
    assert ("pins", None) in checks(verify(exp, rows, None))


# ---- the ledger field names ----

NEW = {"connector", "provider", "player_model", "cost_basis", "preset", "tokens_in", "tokens_out", "run_config_sha256", "budget_shown", "claims_told", "note_limit", "turn_cap",
       "step_deadline_secs", "rebuild_secs", "continue_until_budget", "max_resumes", "told_placement", "why", "history_steps", "goal", "goal_text", "lose", "tick_budget"}


def test_the_ledger_field_names_are_the_same_in_the_ledger_the_row_builders_and_the_exporter():
    import sys
    sys.path.insert(0, str(REPO / "scripts"))
    import mlflow_export
    assert NEW <= set(exp_ledger.OPTIONAL)
    assert set(exp_row.PLAYER_FIELDS) | set(exp_row.SETTING_FIELDS) | set(relay_lib.CHILD_FIELDS) | {"run_config_sha256"} == NEW
    assert set(exp_row.SETTING_FIELDS[:4]) == set(exp_runstore.OPTIONAL_COUNT_KEYS) and "run_config_sha256" in relay_lib.ROW_ARGS and not set(relay_lib.CHILD_FIELDS) & set(relay_lib.ROW_ARGS)
    assert not set(exp_row.PLAYER_FIELDS + exp_row.SETTING_FIELDS) & set(exp_row.CALLER), "the harness stamps them: a caller cannot"
    assert set(relay_lib.CHILD_FIELDS) | {"run_config_sha256"} <= set(exp_row.CALLER)
    sent = set(mlflow_export.PARAMS) | set(mlflow_export.TAGS) | set(mlflow_export.METRICS)
    assert sent <= set(exp_ledger.FIELDS), sorted(sent - set(exp_ledger.FIELDS))
    assert NEW <= sent
    assert set(exp_row.PLAYER_FIELDS) | set(exp_row.SETTING_FIELDS) <= set(mlflow_export.PARAMS) and {"tokens_in", "tokens_out"} <= set(mlflow_export.METRICS) and "run_config_sha256" in mlflow_export.TAGS


def test_the_rehearsal_of_a_manifest_with_player_tables_passes_verify(new_exp, fake_bin, fast_rehearsal):
    """The simulated rows carry connector, provider and player_model, which verify wants on every row of such a manifest."""
    exp = player_exp(new_exp, *MIXED)
    rec = exp_rehearsal.finish_record(exp, exp_rehearsal.simulate(exp, fake_bin({"%032x" % 0xc0: plumbing_counts(0)})))
    assert rec["passed"], rec["problems"]
