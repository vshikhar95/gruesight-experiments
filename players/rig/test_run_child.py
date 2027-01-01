"""run-child.sh against a FAKE gruesight (writes a play/config.json segment, records its argv). Run: uv run pytest players/rig"""
import json
import os
import subprocess
import textwrap
from pathlib import Path

HERE = Path(__file__).parent
FAKE = """#!/usr/bin/env python3
import json, os, sys
run = os.environ["GRUESIGHT_RUN"]
open(run + "/argv.json", "w").write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}))
seg = json.loads(os.environ["FAKE_SEG"]) if os.environ.get("FAKE_SEG") else None
if seg is not None:
    p = run + "/play/config.json"
    os.makedirs(run + "/play", exist_ok=True)
    old = json.load(open(p))["segments"] if os.path.exists(p) else []
    json.dump({"segments": old + [seg]}, open(p, "w"))
sys.exit(int(os.environ.get("FAKE_RC", "0")))
"""


def seg(stop="model_done", unknown=0, tok_unknown=0, cost=0.01, reported="r/m", used="u/m"):
    return {"model_requested": "q/m", "model_used": used, "model_reported": reported, "stop_reason": stop,
            "totals": {"requests": 7, "acts": 3, "input_tokens": 100, "output_tokens": 20, "token_unknown_requests": tok_unknown, "cost_usd": cost, "cost_unknown_requests": unknown}}


def launch(tmp_path, provider="openrouter", s=None, rc=0, budget="step_budget = 12\n", allow_paid="", base_url="", api_key_env="", max_tokens=""):
    run = tmp_path / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "config.toml").write_text("[store]\n" + budget)
    fake = tmp_path / "gruesight"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path), "GRUESIGHT_BIN": str(fake), "GRUESIGHT_RUN": str(run), "GRUESIGHT_MODEL": "q/m:free", "GRUESIGHT_PROVIDER": provider,
           "GRUESIGHT_MAX_COST_USD": "0.5", "GRUESIGHT_MAX_TOKENS": max_tokens, "GRUESIGHT_ALLOW_PAID": allow_paid, "GRUESIGHT_BASE_URL": base_url, "GRUESIGHT_API_KEY_ENV": api_key_env, "FAKE_RC": str(rc), "FAKE_SEG": json.dumps(s) if s else ""}
    p = subprocess.run(["bash", str(HERE / "run-child.sh"), "25", "Play.", "--output-format", "json"], env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    argv = json.loads((run / "argv.json").read_text())
    return json.loads(p.stdout), argv


def flag(argv, name):
    return argv["argv"][argv["argv"].index(name) + 1]


def test_success_and_argv(tmp_path):
    out, argv = launch(tmp_path, s=seg())
    assert out == {"type": "result", "subtype": "success", "total_cost_usd": 0.01, "modelUsage": {"r/m": {"inputTokens": 100, "outputTokens": 20}}, "num_turns": 7, "stop_reason": "model_done",
                   "is_error": False}
    a = argv["argv"]
    assert a[0] == "play" and flag(argv, "--max-turns") == "25" and int(flag(argv, "--max-acts")) >= 12 and flag(argv, "--max-cost-usd") == "0.5" and flag(argv, "--prompt") == "Play."
    assert "--allow-paid" not in a and "--base-url" not in a
    assert str(tmp_path / "run") not in argv["cwd"] and "gruesight-" in argv["cwd"], "play runs from a private temp folder, not the run"


def test_allow_paid_and_base_url_only_when_asked(tmp_path):
    _, argv = launch(tmp_path, s=seg(), allow_paid="1", base_url="http://127.0.0.1:1/v1")
    assert "--allow-paid" in argv["argv"] and flag(argv, "--base-url") == "http://127.0.0.1:1/v1"


def test_max_turns(tmp_path):
    out, _ = launch(tmp_path, s=seg(stop="max_turns"))
    assert out["subtype"] == "error_max_turns" and out["is_error"] is False


def test_error_stop_and_nonzero_exit(tmp_path):
    assert launch(tmp_path, s=seg(stop="error: boom"), rc=1)[0]["subtype"] == "error_during_execution"
    assert launch(tmp_path, s=seg(), rc=1)[0]["subtype"] == "error_during_execution"


def test_crash_with_no_segment(tmp_path):
    out, _ = launch(tmp_path, s=None, rc=1)
    assert out["subtype"] == "error_during_execution" and out["total_cost_usd"] is None and "modelUsage" not in out and out["is_error"] is True


def test_a_stale_segment_is_not_reported(tmp_path):
    launch(tmp_path, s=seg())
    out, _ = launch(tmp_path, s=None, rc=1)  # same run, play dies before writing: the old segment must not leak
    assert out["subtype"] == "error_during_execution" and out["total_cost_usd"] is None


def test_cost_unknown_openrouter_is_null_local_and_nvidia_are_zero(tmp_path):
    assert launch(tmp_path, s=seg(unknown=2, cost=0.0))[0]["total_cost_usd"] is None
    (tmp_path / "run" / "play" / "config.json").unlink()
    assert launch(tmp_path, provider="local", s=seg(unknown=2, cost=0.0))[0]["total_cost_usd"] == 0
    (tmp_path / "run" / "play" / "config.json").unlink()
    out, argv = launch(tmp_path, provider="nvidia", s=seg(unknown=2, cost=0.0))
    assert out["total_cost_usd"] == 0 and "--max-cost-usd" not in argv["argv"]
    (tmp_path / "run" / "play" / "config.json").unlink()
    out, argv = launch(tmp_path, provider="openai-chat", base_url="https://api.deepseek.com/v1", api_key_env="DEEPSEEK_API_KEY", s=seg(cost=0.02))
    assert out["total_cost_usd"] == 0.02 and flag(argv, "--api-key-env") == "DEEPSEEK_API_KEY" and flag(argv, "--max-cost-usd") == "0.5"
    # openai-chat with max_tokens keeps the dollar cap and lets a reply omit its cost: the total is what was reported, and `cost_reported` says whether that is all
    (tmp_path / "run" / "play" / "config.json").unlink()
    out, argv = launch(tmp_path, provider="openai-chat", base_url="https://api.deepseek.com/v1", api_key_env="DEEPSEEK_API_KEY", max_tokens="5000", s=seg(unknown=1, cost=0.0))
    assert out["total_cost_usd"] == 0 and out["cost_reported"] is False and out["is_error"] is False
    assert flag(argv, "--max-cost-usd") == "0.5" and flag(argv, "--max-tokens") == "5000" and "--allow-unknown-cost" in argv["argv"]
    for unknown, complete in ((0, True), (1, False)):   # what was reported is never dropped, whether or not it is all of it
        (tmp_path / "run" / "play" / "config.json").unlink()
        out, _ = launch(tmp_path, provider="openai-chat", max_tokens="5000", s=seg(unknown=unknown, cost=2.8))
        assert (out["total_cost_usd"], out["cost_reported"]) == (2.8, complete)
    (tmp_path / "run" / "play" / "config.json").unlink()
    out, _ = launch(tmp_path, provider="openai-chat", base_url="https://api.deepseek.com/v1", api_key_env="DEEPSEEK_API_KEY", max_tokens="5000", s=seg(stop="tokens_unknown", unknown=1, tok_unknown=1, cost=0.0))
    assert out["is_error"] is True and out["total_cost_usd"] is None
    # missing token usage fails closed even if the run closed before the token check ran
    (tmp_path / "run" / "play" / "config.json").unlink()
    out, _ = launch(tmp_path, provider="openai-chat", base_url="https://api.deepseek.com/v1", api_key_env="DEEPSEEK_API_KEY", max_tokens="5000", s=seg(stop="run_closed", unknown=1, tok_unknown=1, cost=0.0))
    assert out["is_error"] is True and out["subtype"] == "error_during_execution" and out["total_cost_usd"] is None


def test_remote_local_and_custom_nvidia_hosts_are_refused(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    fake = tmp_path / "gruesight"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    base = {"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path), "GRUESIGHT_BIN": str(fake), "GRUESIGHT_RUN": str(run), "GRUESIGHT_MODEL": "m", "GRUESIGHT_MAX_COST_USD": "0.5"}
    for extra in (
        {"GRUESIGHT_PROVIDER": "local", "GRUESIGHT_BASE_URL": "https://api.deepseek.com/v1"},
        {"GRUESIGHT_PROVIDER": "local", "GRUESIGHT_API_KEY_ENV": "DEEPSEEK_API_KEY"},
        {"GRUESIGHT_PROVIDER": "nvidia", "GRUESIGHT_BASE_URL": "https://api.openai.com/v1", "GRUESIGHT_API_KEY_ENV": "OPENAI_API_KEY"},
    ):
        p = subprocess.run(["bash", str(HERE / "run-child.sh"), "5", "Play.", "--output-format", "json"], env={**base, **extra}, capture_output=True, text=True)
        assert p.returncode == 2 and p.stdout == "", (extra, p.stderr)


def test_model_never_falls_back_to_requested(tmp_path):
    assert launch(tmp_path, s=seg(reported=None))[0]["modelUsage"].keys() == {"u/m"}
    (tmp_path / "run" / "play" / "config.json").unlink()
    assert "modelUsage" not in launch(tmp_path, s=seg(reported=None, used=None))[0]


def test_no_budget_in_config_gives_a_large_max_acts(tmp_path):
    _, argv = launch(tmp_path, s=seg(), budget="")
    assert int(flag(argv, "--max-acts")) >= 1000000


def launch_key(tmp_path, env_name="OPENROUTER_API_KEY", value="not-a-real-key", via_fd=True):
    run = tmp_path / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "config.toml").write_text("[store]\nstep_budget = 12\n")
    fake = tmp_path / "gruesight"
    fake.write_text(FAKE.replace('open(run + "/argv.json", "w")', 'open(run + "/env.json", "w").write(json.dumps(dict(os.environ)))\nopen(run + "/argv.json", "w")'))
    fake.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path), "GRUESIGHT_BIN": str(fake), "GRUESIGHT_RUN": str(run), "GRUESIGHT_MODEL": "q/m:free", "GRUESIGHT_PROVIDER": "openrouter",
           "GRUESIGHT_MAX_COST_USD": "0.5", "FAKE_SEG": json.dumps(seg())}
    r, w = os.pipe()
    os.write(w, value.encode())  # no trailing newline, as the relay's printf '%s'
    os.close(w)
    if via_fd:
        env["GRUESIGHT_KEY_ENV"] = env_name
        env["GRUESIGHT_KEY_FD"] = "7"   # the relay's number; os.pipe's own can be 100 or more under pytest-xdist, which run-child.sh refuses
    p = subprocess.run(["bash", "-c", 'exec bash "$0" "$@" 7<&%d' % r, str(HERE / "run-child.sh"), "25", "Play.", "--output-format", "json"], env=env, capture_output=True, text=True, pass_fds=(r,))
    os.close(r)
    return p, run


def test_key_on_an_fd_reaches_play_by_env_never_argv(tmp_path):
    p, run = launch_key(tmp_path)
    assert p.returncode == 0, p.stderr
    assert json.loads((run / "env.json").read_text())["OPENROUTER_API_KEY"] == "not-a-real-key"
    assert "not-a-real-key" not in (run / "argv.json").read_text() + p.stdout + p.stderr
    p2, run2 = launch_key(tmp_path / "ds", env_name="DEEPSEEK_API_KEY", value="ds-secret")
    assert p2.returncode == 0, p2.stderr
    assert json.loads((run2 / "env.json").read_text())["DEEPSEEK_API_KEY"] == "ds-secret"
    assert "--api-key-env" in json.loads((run2 / "argv.json").read_text())["argv"]
    assert "ds-secret" not in (run2 / "argv.json").read_text() + p2.stdout + p2.stderr


def test_empty_key_or_unknown_name_is_refused(tmp_path):
    for kw in ({"value": ""}, {"env_name": "PATH"}, {"env_name": "GRUESIGHT_BIN"}, {"env_name": "gsk_FAKE"}):
        p, run = launch_key(tmp_path, **kw)
        assert p.returncode == 2 and p.stdout == "" and not (run / "argv.json").exists(), kw


def after(tmp_path, s, *args, provider="openrouter", rc=0, folder="note", **env):
    """A call after the run, against a fake play that adds segment `s` to the folder it is told to record in and answers "42"."""
    run = tmp_path / "run"
    fake = tmp_path / "gruesight"
    fake.write_text(FAKE.replace('p = run + "/play/config.json"', 'p = sys.argv[sys.argv.index("--record") + 1] + "/config.json"').replace("sys.exit", "print(42)\nsys.exit"))
    e = {"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path), "GRUESIGHT_BIN": str(fake), "GRUESIGHT_MODEL": "q/m:free", "GRUESIGHT_PROVIDER": provider, "GRUESIGHT_MAX_COST_USD": "0.5",
         "GRUESIGHT_RECORD": str(run / "cycle" / folder), "FAKE_RC": str(rc), "FAKE_SEG": json.dumps(s) if s else "", **env}
    p = subprocess.run(["bash", str(HERE / "run-child.sh"), "6", "Learnt?", "--output-format", "json", *args], env=e, capture_output=True, text=True)
    assert p.returncode == (1 if rc else 0), p.stderr
    return json.loads(p.stdout), json.loads((run / "argv.json").read_text())


def test_calls_after_the_run_and_their_cumulative_cost(tmp_path):
    run = {"GRUESIGHT_RUN": str(tmp_path / "run")}
    s = {"session_id": "tool-loop-r1"}
    assert launch(tmp_path, s={**seg(cost=0.1), **s})[0]["session_id"] == "tool-loop-r1", "the relay keeps it for the note method"
    out, argv = after(tmp_path, {**seg(cost=0.1), **s}, "--resume", "tool-loop-r1", **run)
    assert (flag(argv, "--resume"), flag(argv, "--record"), "--ask" in argv["argv"]) == ("tool-loop-r1", str(tmp_path / "run/cycle/note"), False)
    assert (out["total_cost_usd"], out["session_id"], "result" in out) == (0.2, "tool-loop-r1", False)
    out, argv = after(tmp_path, {**seg(cost=0.1), "fresh": True}, RUN_MODE="writer")
    assert "--ask" in argv["argv"] and "--resume" not in argv["argv"] and (out["total_cost_usd"], out["result"], "session_id" in out) == (0.1, "42", False)
    assert after(tmp_path, {**seg(cost=0.1), **s}, "--resume", "tool-loop-r1", **run)[0]["total_cost_usd"] == 0.3, "the fresh question is no part of the session"
    assert after(tmp_path, {**seg(cost=0.1), **s}, "--resume", "tool-loop-r1", folder="probe", **run)[0]["total_cost_usd"] == 0.4
    out, _ = after(tmp_path, None, "--resume", "tool-loop-r1", rc=1, **run)
    assert out["is_error"] and out["total_cost_usd"] is None
    assert after(tmp_path, {**seg(unknown=1), **s}, "--resume", "tool-loop-r1", **run)[0]["total_cost_usd"] is None
