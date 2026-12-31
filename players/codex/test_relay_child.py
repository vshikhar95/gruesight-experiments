"""relay-child.sh: the converter against the real fixtures (codex 0.163), and the wall-clock path against a FAKE codex. Run: uv run pytest players/codex"""
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import relay_child  # noqa: E402

FAKE_CODEX = """#!/usr/bin/env python3
import glob, os, shutil, sys, time
mode = "@MODE@"
fx = "@FIXTURES@"
if "--version" in sys.argv:
    print("codex-cli 0.0-fake"); sys.exit(0)
d = os.path.join(os.environ["CODEX_HOME"], "sessions", "2026", "12", "01"); os.makedirs(d)
shutil.copy(fx + "/rollout-trimmed.jsonl", d + "/rollout-fake.jsonl")
sys.stdout.write(open(fx + "/codex.jsonl").read()); sys.stdout.flush()
if mode == "hang": time.sleep(60)
sys.exit(3 if mode == "fail" else 0)
"""
FAKE_BIN = """#!/usr/bin/env bash
case $1 in mcp-timeouts) echo 1000 ;; esac
"""


def out_dir(tmp_path, with_rollout=True):
    out = tmp_path / "out"
    out.mkdir()
    shutil.copy(HERE / "fixtures/codex.jsonl", out)
    if with_rollout:
        shutil.copy(HERE / "fixtures/rollout-trimmed.jsonl", out)
    return str(out)


def test_converter_reads_model_and_tokens_from_the_fixtures(tmp_path):
    assert relay_child.result(out_dir(tmp_path), 0, False) == {
        "type": "result", "subtype": "success", "total_cost_usd": 0, "cost_basis": "subscription", "num_turns": 1, "stop_reason": "completed", "is_error": False,
        "session_id": "01a23179-f0f2-7703-845c-3ffc7450f624", "modelUsage": {"gpt-6-luna": {"inputTokens": 8162, "outputTokens": 5}}}


def test_tokens_of_a_resumed_thread_are_the_last_turns_not_the_sum(tmp_path):
    turn = lambda i, o: json.dumps({"type": "turn.completed", "usage": {"input_tokens": i, "output_tokens": o}}) + "\n"
    (tmp_path / "codex.jsonl").write_text(turn(155745, 900) + turn(301257, 1700))
    assert relay_child.tokens(str(tmp_path)) == (2, 301257, 1700)


def test_converter_subtypes_and_missing_model(tmp_path):
    out = out_dir(tmp_path, with_rollout=False)
    r = relay_child.result(out, 3, False)
    assert (r["subtype"], r["is_error"], "modelUsage" in r) == ("error_during_execution", True, False)
    r = relay_child.result(out, -15, True)
    assert (r["subtype"], r["is_error"], r["stop_reason"]) == ("error_max_turns", False, "wall_time")
    assert relay_child.result(str(tmp_path / "nothing"), 1, False)["num_turns"] == 0


def launch(tmp_path, mode, wall):
    home, run, bindir = tmp_path / "home", tmp_path / "run", tmp_path / "bin"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex/auth.json").write_text("{}")
    run.mkdir()
    bindir.mkdir()
    (bindir / "codex").write_text(FAKE_CODEX.replace("@MODE@", mode).replace("@FIXTURES@", str(HERE / "fixtures")))
    (bindir / "codex").chmod(0o755)
    fake = bindir / "playtrace"
    fake.write_text(FAKE_BIN)
    fake.chmod(0o755)
    env = {"PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home), "TMPDIR": str(tmp_path), "PLAYTRACE_BIN": str(fake), "PLAYTRACE_RUN": str(run), "PLAYTRACE_MODEL": "any",
           "PLAYTRACE_WALL_SECS": str(wall)}
    p = subprocess.run(["bash", str(HERE / "relay-child.sh"), "25", "Play.", "--output-format", "json"], env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_success_failure_and_the_wall_limit(tmp_path):
    (tmp_path / "a").mkdir()
    r = launch(tmp_path / "a", "ok", 60)
    assert (r["subtype"], r["total_cost_usd"], r["cost_basis"], r["modelUsage"]) == ("success", 0, "subscription", {"gpt-6-luna": {"inputTokens": 8162, "outputTokens": 5}})
    (tmp_path / "b").mkdir()
    assert launch(tmp_path / "b", "fail", 60)["subtype"] == "error_during_execution"
    (tmp_path / "c").mkdir()
    r = launch(tmp_path / "c", "hang", 2)
    assert r["subtype"] == "error_max_turns" and "gpt-6-luna" in r["modelUsage"], r  # the rollout was still copied after the kill


def test_wall_secs_is_required(tmp_path):
    p = subprocess.run(["bash", str(HERE / "relay-child.sh"), "25", "Play."], env={"PATH": os.environ["PATH"], "PLAYTRACE_RUN": "x", "PLAYTRACE_MODEL": "m"}, capture_output=True, text=True)
    assert p.returncode == 2 and "PLAYTRACE_WALL_SECS" in p.stderr and p.stdout == ""


# The resume loop: each fake `codex` call plays 2 of 7 steps; the fake `playtrace resume-prompt` applies the budget and MAX (the real rule is tested in tests/play.rs).
RESUME_CODEX = """#!/usr/bin/env python3
import json, os, signal, sys
if "--version" in sys.argv: print("codex-cli 0.0-fake"); sys.exit(0)
d = os.environ["PLAYTRACE_RUN"]
with open(d + "/calls", "a") as f: f.write(json.dumps([sys.argv[1:], os.getcwd(), os.environ["CODEX_HOME"], os.environ.get("PLAYTRACE_RESUMED"), sorted(k for k in os.environ if k.startswith("PLAYTRACE_")), os.environ["HOME"]]) + "\\n")
with open(d + "/steps", "a") as f: f.write("x" * int("@STEPS@"))
if "resume" not in sys.argv: print(json.dumps({"type": "thread.started", "thread_id": "tid-1"}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}))
if "@TERM@":  # the wall kill, with a codex that still exits 0
    signal.signal(signal.SIGTERM, signal.SIG_IGN); os.killpg(0, signal.SIGTERM)
"""
RESUME_BIN = """#!/usr/bin/env bash
case $1 in
  mcp-timeouts) echo 1000 ;;
  resume-prompt) n=$(wc -c < "$2/steps"); [ "$n" -gt 0 ] && [ "$n" -lt 7 ] && [ "$(cat "$2/asked" 2> /dev/null | wc -c)" -lt "$PLAYTRACE_FAKE_MAX" ] && printf x >> "$2/asked" && echo "left $((7 - n))" ;;
esac
exit 0
"""


@pytest.mark.parametrize("steps,max_resumes,term,left", [(2, 20, "", [5, 3, 1]), (2, 2, "", [5, 3]), (0, 20, "", []), (2, 20, "1", [])])
def test_resume_loop(tmp_path, steps, max_resumes, term, left):
    home, run, bindir, out = tmp_path / "home", tmp_path / "run", tmp_path / "bin", tmp_path / "out"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex/auth.json").write_text("{}")
    run.mkdir()
    bindir.mkdir()
    for name, text in (("codex", RESUME_CODEX), ("playtrace", RESUME_BIN)):
        (bindir / name).write_text(text.replace("@STEPS@", str(steps)).replace("@TERM@", term))
        (bindir / name).chmod(0o755)
    env = {"PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home), "TMPDIR": str(tmp_path), "PLAYTRACE_BIN": str(bindir / "playtrace"), "PLAYTRACE_RUN": str(run),
           "PLAYTRACE_FAKE_MAX": str(max_resumes), "PLAYTRACE_ROLE": "player", "PLAYTRACE_KEY_ENV": "SOME_KEY", "PLAYTRACE_RESUMED": "1"}  # a stray mark in the caller's env must not reach the first launch
    p = subprocess.run(["bash", str(HERE / "run-child.sh"), str(out), "m", "Play."], env=env, capture_output=True, text=True, timeout=60, start_new_session=True)  # own group: the TERM case signals it
    assert p.returncode == 0, p.stderr
    calls = [json.loads(line) for line in (run / "calls").read_text().splitlines()]
    first, rest = calls[0], calls[1:]
    assert [c[0][-2:] for c in rest] == [["tid-1", "left %d" % n] for n in left]
    assert first[3] is None and [c[3] for c in rest] == ["1"] * len(left)
    assert "PLAYTRACE_RESUMED" in tomllib.loads((HERE / "config.toml").read_text())["mcp_servers"]["playtrace"]["env_vars"]  # else codex drops it
    assert first[4] == ["PLAYTRACE_ROLE", "PLAYTRACE_RUN"], "only the variables config.toml lists reach codex"
    assert first[5] != str(home) and 'mcp_servers.playtrace.env.HOME="%s"' % home in first[0], "codex gets an empty HOME, its MCP server the real one"
    for argv, cwd, codex_home, *_ in rest:
        assert argv[:2] == ["exec", "resume"] and not {"--last", "-C", "-s"} & set(argv)
        assert {"--strict-config", "--ignore-rules", "--skip-git-repo-check", "--json", "-m", "-o", "-c"} <= set(argv)
        assert codex_home == first[2] and os.path.basename(cwd) == "cwd"
    assert (out / "resumes.txt").read_text().strip() == str(len(left))
    assert relay_child.tokens(str(out))[0] == 1 + len(left)  # appended, not overwritten


# After the run: a fake `codex` that keeps a session as the real one does (a resume appends to the same file) and says what it was started with.
SESSION_CODEX = """#!/usr/bin/env python3
import glob, json, os, sys
if "--version" in sys.argv: print("codex-cli 0.0-fake"); sys.exit(0)
home, argv, sid = os.environ["CODEX_HOME"], sys.argv[1:], "0199-abc"
old = glob.glob(home + "/sessions/2026/12/01/rollout-2026-12-01T10-00-00-*.jsonl")
if "resume" in argv: path = old[0]; assert argv[-2] in path
else:
    sid = sid if not old and argv[-1] == "Play." else "0200-fresh"
    d = home + "/sessions/2026/12/01"; os.makedirs(d); path = d + "/rollout-2026-12-01T10-00-00-%s.jsonl" % sid
    open(path, "w").write(json.dumps({"type": "session_meta", "payload": {"id": sid}}) + "\\n"); print(json.dumps({"type": "thread.started", "thread_id": sid}))
held = open(path).read()
open("@LOG@", "a").write(json.dumps({"argv": argv, "held": held, "config": open(home + "/config.toml").read(), "env": {k: v for k, v in os.environ.items() if k.startswith("PLAYTRACE_")}}) + "\\n")
with open(path, "a") as f:
    for row in ({"type": "turn_context", "payload": {"model": "g"}}, {"type": "said", "payload": {"to": argv[-1]}}, {"type": "token_usage_record", "payload": {"usage": {"input_tokens": 10, "output_tokens": 1}}}): f.write(json.dumps(row) + "\\n")
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 999, "output_tokens": 99}}))
open(argv[argv.index("-o") + 1], "w").write("42")
sys.exit(3 if argv[-1] == "Fail." else 0)
"""


def test_after_the_run_the_session_goes_on_or_a_fresh_question_is_asked(tmp_path):
    home, run, bindir, log = tmp_path / "home", tmp_path / "run", tmp_path / "bin", tmp_path / "log"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex/auth.json").write_text("{}")
    run.mkdir()
    bindir.mkdir()
    for name, text in (("codex", SESSION_CODEX.replace("@LOG@", str(log))), ("playtrace", FAKE_BIN)):
        (bindir / name).write_text(text)
        (bindir / name).chmod(0o755)

    def call(prompt, *args, rc=0, **more):
        env = {"PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(home), "TMPDIR": str(tmp_path), "PLAYTRACE_BIN": str(bindir / "playtrace"), "PLAYTRACE_MODEL": "g", "PLAYTRACE_WALL_SECS": "60", **more}
        p = subprocess.run(["bash", str(HERE / "relay-child.sh"), "6", prompt, "--output-format", "json", *args], env=env, capture_output=True, text=True, timeout=60)
        assert p.returncode == rc, p.stderr
        return json.loads(p.stdout), json.loads(log.read_text().splitlines()[-1]) if log.exists() else None

    kept = lambda d: ["".join(json.loads(l)["payload"].get("to", "") for l in f.read_text().splitlines()) for f in sorted((run / "cycle" / d).glob("rollout-*"))]
    bound = {"PLAYTRACE_RUN": str(run), "PLAYTRACE_ROLE": "reflect"}
    note, probe = ({"PLAYTRACE_RECORD": str(run / "cycle" / d)} for d in ("note", "probe"))
    sid = call("Play.", PLAYTRACE_RUN=str(run))[0]["session_id"]
    assert sid == "0199-abc"
    out, got = call("Learnt?", "--resume", sid, **bound, **note)
    assert got["argv"][:2] == ["exec", "resume"] and got["argv"][-2:] == [sid, "Learnt?"] and got["env"] == {**bound, "PLAYTRACE_RESUMED": "1"} and got["held"].count("Play.") == 1
    assert (out["subtype"], out["session_id"], out["num_turns"], out["total_cost_usd"], out["modelUsage"]) == ("success", sid, 1, 0, {"g": {"inputTokens": 10, "outputTokens": 1}}), "this call's tokens, not the session's"
    # a fresh question between two resumes: no game server, nothing of the run, and no part of the session
    out, got = call("Aside?", RUN_MODE="writer", **note)
    assert out["result"] == "42" and "session_id" not in out and "resume" not in got["argv"] and "Play." not in got["held"] and got["env"] == {}
    assert "[mcp_servers" not in got["config"] and "mcp_servers" not in " ".join(got["argv"]) and "shell_tool = false" in got["config"]
    _, got = call("More?", "--resume", sid, **bound, **note)
    assert kept("codex") == ["Play."] and kept("note") == ["Learnt?", "Aside?", "More?"], "each file holds only what its call added"
    # a probe after the note method goes on from where that ended
    _, got = call("Now?", "--resume", sid, **bound, **probe)
    assert [json.loads(l)["payload"].get("to") for l in got["held"].splitlines() if "said" in l] == ["Play.", "Learnt?", "More?"] and got["held"].count("session_meta") == 1
    out, _ = call("Fail.", "--resume", sid, rc=1, **bound, **probe)
    assert out["is_error"] and kept("probe") == ["Now?", "Fail."]
    n = len(log.read_text().splitlines())
    assert call("x", "--resume", "0200-fresh", rc=1, **bound, **note)[0]["is_error"] and call("x", "--resume", "../x", rc=1, **bound, **note)[0]["is_error"]
    assert len(log.read_text().splitlines()) == n, "another session's id starts nothing"
