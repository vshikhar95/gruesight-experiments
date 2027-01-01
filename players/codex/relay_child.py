"""Helper of relay-child.sh (stdlib only): run players/codex/run-child.sh under a wall-clock limit and print ONE Claude-shaped result JSON.
Model: the last `turn_context` line of the copied rollout-*.jsonl (payload.model, what Codex ran the turn with). Tokens: the usage of the last `turn.completed` in codex.jsonl (it is cumulative over a thread, resumes included).
usage: relay_child.py PROMPT [--resume SID | --ask]; the two after-run calls record into GRUESIGHT_RECORD, report only their own tokens and exit 1 when they fail."""
import glob
import json
import os
import signal
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GRACE_SECS = 20  # after SIGTERM, run-child.sh still copies the rollout and cleans up; then the group is killed


def lines(path):
    try:
        with open(path) as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    pass
    except OSError:
        return


def reported_model(out, files=None):
    model = None
    for f in files or sorted(glob.glob(out + "/rollout-*.jsonl")):
        for d in lines(f):
            if d.get("type") == "turn_context" and (d.get("payload") or {}).get("model"):
                model = d["payload"]["model"]
    return model


def tokens(out):
    done = [d.get("usage") or {} for d in lines(out + "/codex.jsonl") if d.get("type") == "turn.completed"]
    last = done[-1] if done else {}
    return len(done), last.get("input_tokens", 0), last.get("output_tokens", 0)


def session_id(out):
    return next((d.get("thread_id") for d in lines(out + "/codex.jsonl") if d.get("type") == "thread.started"), None)


def new_tokens(part):
    """The tokens of one after-run call: the usage of every model response in the part of the rollout it added."""
    used = [(d.get("payload") or {}).get("usage") or {} for d in lines(part) if d.get("type") == "token_usage_record"]
    return len(used), sum(u.get("input_tokens", 0) for u in used), sum(u.get("output_tokens", 0) for u in used)


def after_result(out, rc, timed_out, before, ask, sid):
    """`before`: the rollout parts the folder held already."""
    new = sorted(set(glob.glob(out + "/rollout-*.jsonl")) - set(before))
    res = result(out, rc if new or rc else 1, timed_out)
    res.pop("modelUsage", None)
    res.pop("session_id", None)   # the first thread the folder names: another call's
    if new:
        res["num_turns"], tin, tout = new_tokens(new[-1])
        model = reported_model(out, new[-1:])
        if model:
            res["modelUsage"] = {model: {"inputTokens": tin, "outputTokens": tout}}
    if not ask:
        res["session_id"] = sid
    elif not res["is_error"] and not timed_out:
        try:
            with open(out + "/last.txt") as f:
                res["result"] = f.read()
        except OSError:
            res.update(subtype="error_during_execution", is_error=True, stop_reason="no_answer")
    return res


def result(out, rc, timed_out):
    turns, tin, tout = tokens(out)
    sub = "error_max_turns" if timed_out else "error_during_execution" if rc != 0 else "success"
    res = {"type": "result", "subtype": sub, "total_cost_usd": 0, "cost_basis": "subscription", "num_turns": turns,
           "stop_reason": "wall_time" if timed_out else "codex_exit_%d" % rc if rc else "completed", "is_error": sub == "error_during_execution"}
    model = reported_model(out)
    if model:
        res["modelUsage"] = {model: {"inputTokens": tin, "outputTokens": tout}}
    if session_id(out):
        res["session_id"] = session_id(out)   # what a note method's `resume` is given
    return res


def run(prompt, after=(), env=os.environ):
    out = env["GRUESIGHT_RECORD"] if after else env["GRUESIGHT_RUN"] + "/cycle/codex"
    before = glob.glob(out + "/rollout-*.jsonl")
    wall = int(env["GRUESIGHT_WALL_SECS"])
    p = subprocess.Popen(["bash", HERE + "/run-child.sh", out, env["GRUESIGHT_MODEL"], prompt, *after], stdout=sys.stderr, start_new_session=True)
    timed_out = False
    try:
        rc = p.wait(timeout=wall)
    except subprocess.TimeoutExpired:
        timed_out = True
        os.killpg(p.pid, signal.SIGTERM)
        try:
            rc = p.wait(timeout=GRACE_SECS)
        except subprocess.TimeoutExpired:
            rc = -9
        try:
            os.killpg(p.pid, signal.SIGKILL)  # anything of the group still alive
        except ProcessLookupError:
            pass
    if after:
        return after_result(out, rc, timed_out, before, after[0] == "--ask", after[-1])
    return result(out, rc, timed_out)


if __name__ == "__main__":
    try:
        res = run(sys.argv[1], sys.argv[2:])
    except Exception as e:  # always one JSON line
        print("relay-child: %s" % e, file=sys.stderr)
        res = {"type": "result", "subtype": "error_during_execution", "total_cost_usd": 0, "cost_basis": "subscription", "num_turns": 0, "stop_reason": "relay_child_error", "is_error": True}
    print(json.dumps(res))
    sys.exit(1 if sys.argv[2:] and res["is_error"] else 0)
