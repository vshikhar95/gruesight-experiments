#!/usr/bin/env python3
"""Does this machine's Claude Code or Codex still work as a playtrace player? Runs the real program through its launcher (players/claude-mcp, players/codex) on the mock
game, against a scripted model on this machine: no login is read, nothing is paid, nothing leaves the machine. A few seconds. Run it before an experiment and after an update.
usage: scripts/check_player_cli.py claude|codex [--bin playtrace]     exit 0 = every check passed, 1 = one failed, 2 = it could not run
What it checks: the program starts, is offered only the game's tools, plays a step, is told to go on when it stops too early, stops at the goal, and a player that only
talks ends `player_stuck`. scripts/probe_codex_isolation.py checks what a Codex player could reach besides the game."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTED = {"claude": ("2.1.330", "2.1.358"), "codex": ("0.163.0", "0.180.0")}   # the versions this check last passed with (2026-12-30): another one is only worth a look, not a failure
CLAUDE_TOOLS = {"mcp__playtrace__step", "mcp__playtrace__look", "mcp__playtrace__help", "DeferredToolPlaceholder"}   # the last is Claude Code's own: an empty marker, not a tool
# every other address goes to a proxy that isn't there, so a program that ignores the scripted model fails instead of reaching a real service
LOCAL_ONLY = {k: v for p in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY") for k, v in ((p, "http://127.0.0.1:9"), (p.lower(), "http://127.0.0.1:9"))} | {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
GOES_ON = "The run continues: the goal is not reached yet. Keep playing."


class Model(BaseHTTPRequestHandler):
    """The Anthropic Messages and the OpenAI Responses API with scripted answers: a string is a reply, a dict a `step` call; the last one repeats."""
    script, asked = [], []

    def log_message(self, *_):
        pass

    def _head(self, status, kind="application/json"):
        self.send_response(status)
        self.send_header("content-type", kind)
        self.end_headers()

    def do_HEAD(self):
        self._head(200)

    def do_GET(self):
        self._head(200)
        self.wfile.write(b'{"data":[],"models":[]}')

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        if "count_tokens" in self.path:
            self._head(200)
            return self.wfile.write(b'{"input_tokens":1}')
        codex = "responses" in self.path
        if not codex and not (q.get("stream") and "messages" in self.path):
            return self._head(404)
        # Claude Code may ask small side questions (a title, say); only a request that offers tools is the player's turn
        player = codex or bool(q.get("tools"))
        say = Model.script[min(len(Model.asked), len(Model.script) - 1)] if player else "ok"
        if player:
            Model.asked.append(q)
        self._head(200, "text/event-stream")
        for kind, data in (codex_reply if codex else claude_reply)(len(Model.asked), say, q):
            self.wfile.write(("event: %s\ndata: %s\n\n" % (kind, json.dumps({"type": kind, **data}))).encode())


def codex_reply(i, say, q):
    if isinstance(say, str):
        item = {"type": "message", "role": "assistant", "id": "m%d" % i, "content": [{"type": "output_text", "text": say}]}
    elif any(t.get("name") == "exec" for t in q.get("tools", [])):   # code mode: every tool is reached through a script
        item = {"type": "custom_tool_call", "id": "x%d" % i, "call_id": "c%d" % i, "name": "exec", "input": "text(await tools.mcp__playtrace__step(%s))" % json.dumps(say)}
    else:
        item = {"type": "function_call", "id": "f%d" % i, "call_id": "c%d" % i, "name": "step", "namespace": "mcp__playtrace", "arguments": json.dumps(say)}
    usage = {"input_tokens": 1, "input_tokens_details": None, "output_tokens": 1, "output_tokens_details": None, "total_tokens": 2}
    return [("response.created", {"response": {"id": "r%d" % i}}), ("response.output_item.done", {"item": item}), ("response.completed", {"response": {"id": "r%d" % i, "usage": usage}})]


def claude_reply(i, say, q):
    text = isinstance(say, str)
    block = {"type": "text", "text": ""} if text else {"type": "tool_use", "id": "toolu_%d" % i, "name": "mcp__playtrace__step", "input": {}}
    delta = {"type": "text_delta", "text": say} if text else {"type": "input_json_delta", "partial_json": json.dumps(say)}
    message = {"id": "msg_%d" % i, "type": "message", "role": "assistant", "model": q.get("model"), "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}
    return [("message_start", {"message": message}), ("content_block_start", {"index": 0, "content_block": block}), ("content_block_delta", {"index": 0, "delta": delta}),
            ("content_block_stop", {"index": 0}), ("message_delta", {"delta": {"stop_reason": "end_turn" if text else "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 1}}), ("message_stop", {})]


def play(cli, program, pt, tmp, port, name, store, script):
    """One run with the real program and a scripted model: (exit code, how the run ended, the reminders, the model's requests, the program's errors)."""
    d = tmp / name
    for p in ("game/runs", "home/.codex", "bin"):
        (d / p).mkdir(parents=True)
    (d / "game/playtrace.toml").write_text('adapter = ["python3", %s]\nhash_interval = 30\n' % json.dumps(str(ROOT / "tests/mock_adapter.py")))
    (d / "run.toml").write_text('[store]\ngoal = "coin"\n' + store)
    env = {"PATH": os.environ["PATH"], "HOME": str(d / "home"), "TMPDIR": str(tmp), "USER": "check", **LOCAL_ONLY, "PLAYTRACE_BIN": str(pt), "PLAYTRACE_GAME": str(d / "game")}
    r = subprocess.run([str(pt), "new", str(d / "game"), "--config", str(d / "run.toml")], cwd=d, env=env, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("check_player_cli: no run: " + r.stderr)
    run = d / next(line for line in r.stdout.splitlines() if line.startswith("run "))[4:]
    subprocess.run([str(pt), "daemon", "start", str(run), "--game", str(d / "game")], env=env, check=True, capture_output=True)
    env.update(PLAYTRACE_RUN=str(run), PLAYTRACE_ROLE="player")
    Model.script, Model.asked = script, []
    url = "http://127.0.0.1:%d" % port
    if cli == "claude":
        env.update(ANTHROPIC_BASE_URL=url, ANTHROPIC_API_KEY="none", PLAYTRACE_MODEL="claude-haiku-5-5", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        argv = ["bash", str(ROOT / "players/claude-mcp/run-child.sh"), "40", "Play.", "--output-format", "stream-json", "--verbose"]
    else:
        # the launcher's `codex` is the real one with the scripted model as its provider (after `exec`: 0.163 ignores a provider given before it); its login is an empty file made here
        (d / "home/.codex/auth.json").write_text('{"OPENAI_API_KEY":"none"}')
        provider = 'model_providers.check={name="check",base_url="%s/v1",wire_api="responses"}' % url
        (d / "bin/codex").write_text('#!/usr/bin/env bash\n[ "$1" = exec ] || exec "%s" "$@"\nshift\nexec "%s" exec -c \'model_provider="check"\' -c \'%s\' "$@"\n' % (program, program, provider))
        (d / "bin/codex").chmod(0o755)
        env["PATH"] = "%s:%s" % (d / "bin", env["PATH"])
        argv = ["bash", str(ROOT / "players/codex/run-child.sh"), str(d / "out"), "gpt-6-luna", "Play."]
    try:
        p = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        code, err = p.returncode, p.stderr
    except subprocess.TimeoutExpired:
        code, err = "none after 120 s", ""
    subprocess.run([str(pt), "daemon", "stop", str(run)], env=env, capture_output=True)
    last = json.loads((run / "trace.jsonl").read_text().splitlines()[-1])
    f = run / "reminders.jsonl"
    return code, last["data"]["reason"] if last.get("kind") == "run_end" else "still open", [json.loads(x)["text"] for x in f.read_text().splitlines()] if f.exists() else [], Model.asked, err


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cli", choices=sorted(TESTED))
    ap.add_argument("--bin", default=os.environ.get("PLAYTRACE_BIN") or shutil.which("playtrace") or str(ROOT.parent / "playtrace/target/release/playtrace"), help="the playtrace binary of the experiment")
    a = ap.parse_args()
    program, pt = shutil.which(a.cli), Path(a.bin).resolve()
    if not program or not os.access(pt, os.X_OK):
        print("check_player_cli: no %s" % (a.cli if not program else pt), file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="playtrace-check.")).resolve()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        version = subprocess.run([program, "--version"], env={"PATH": os.environ["PATH"], "HOME": str(tmp)}, capture_output=True, text=True).stdout.strip()
        print("%s: %s%s" % (a.cli, version, "" if any(v in version for v in TESTED[a.cli]) else " (this check last passed with %s)" % " and ".join(TESTED[a.cli])))
        goal = play(a.cli, program, pt, tmp, server.server_port, "goal", "", [{"action": "wait 1"}, "I am finished.", {"action": "hold right 30"}, "Reached it."])
        # more reminders than Claude Code's own cap of 8
        stuck = play(a.cli, program, pt, tmp, server.server_port, "stuck", "max_resumes = 10\n", [{"action": "wait 1"}, "I am finished."])
        checks = [("it plays and stops at the goal", goal[:2] == (0, "goal_reached"), "exit %s, the run ended: %s; %s" % (goal[0], goal[1], goal[4][-600:])),
                  ("told to go on when it stopped early, inside its own session", goal[2] == [GOES_ON] and len(goal[3]) == 4 and GOES_ON in json.dumps(goal[3][2]), "reminders %s, %d requests" % (goal[2], len(goal[3]))),
                  ("a player that only talks ends as stuck", stuck[:2] == (0, "player_stuck") and len(stuck[2]) == 10, "exit %s, the run ended: %s after %d reminders" % (stuck[0], stuck[1], len(stuck[2])))]
        if a.cli == "claude":
            offered = {t.get("name") for q in goal[3] for t in q["tools"]}
            checks.append(("it is offered only the game's tools", offered and offered <= CLAUDE_TOOLS, sorted(offered - CLAUDE_TOOLS)))
        for what, ok, detail in checks:
            print("%s %s%s" % ("ok  " if ok else "FAIL", what, "" if ok else ": %s" % detail))
        return 0 if all(ok for _, ok, _ in checks) else 1
    finally:
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
