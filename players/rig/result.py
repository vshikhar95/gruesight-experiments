"""Helper of run-child.sh (stdlib only): `result.py budget RUN`, `result.py count RUN`,
`result.py result RUN PROVIDER PLAY_RC SEGMENTS_BEFORE [ANSWER_FILE]` (prints one Claude-shaped result JSON from the last NEW segment of the call's config.json).
The segments are RUN/play/config.json's, or for a call after the run (GRUESIGHT_RECORD) that folder's."""
import json
import os
import re
import sys


def segments(run, folder=None):
    try:
        with open((folder or os.environ.get("GRUESIGHT_RECORD") or run + "/play") + "/config.json") as f:
            return json.load(f)["segments"]
    except Exception:
        return []


def budget(run):
    # The run's config copy; a run without a step_budget there (a fork inherits) gets a number no play can reach.
    try:
        with open(run + "/config.toml") as f:
            return int(re.search(r"^\s*step_budget\s*=\s*(\d+)", f.read(), re.M).group(1)) + 1
    except Exception:
        return 1000000


def session_totals(run, before):
    """The totals of the player's session up to this call: its play, the note method's calls, and this folder's earlier ones. A fresh question is no part of it."""
    record, note = os.path.realpath(os.environ["GRUESIGHT_RECORD"]), os.path.realpath(run + "/cycle/note")
    segs = segments(run, run + "/play")[-1:] + (segments(run, note) if note != record else []) + segments(run)[:before]
    return [s["totals"] for s in segs if not s.get("fresh")]


def result(run, provider, rc, before, answer=None):
    segs = segments(run)
    seg = segs[-1] if len(segs) > before else None
    if seg is None:
        return {"type": "result", "subtype": "error_during_execution", "total_cost_usd": None, "num_turns": 0, "stop_reason": None, "is_error": True}
    t, stop = seg.get("totals") or {}, seg.get("stop_reason") or ""
    # a resumed session's total is cumulative, as Claude Code's is: note_method.py takes this call's cost as the step from the total before
    parts = [t] if not os.environ.get("GRUESIGHT_RECORD") or seg.get("fresh") else [*session_totals(run, before), t]
    token_capped = (seg.get("max_tokens") or 0) > 0 or (os.environ.get("GRUESIGHT_MAX_TOKENS") or "0") not in ("", "0")
    tokens_unknown = stop == "tokens_unknown" or (token_capped and any(p.get("token_unknown_requests") for p in parts))
    sub = "error_max_turns" if stop == "max_turns" and not tokens_unknown else "error_during_execution" if stop.startswith("error") or tokens_unknown or rc != 0 else "success"
    unpriced = provider in ("local", "nvidia")
    optional = provider == "openai-chat" and token_capped   # a reply may omit its cost: the total is what was reported
    cost = None if tokens_unknown else 0 if unpriced else round(sum(p.get("cost_usd") or 0 for p in parts), 9) if optional or all(p.get("cost_unknown_requests") == 0 for p in parts) else None
    if len(parts) > 1 and not unpriced and sub == "error_during_execution" and not t.get("requests"):
        cost = None   # the call after the run made no request that was answered: what it cost is not known
    out = {"type": "result", "subtype": sub, "total_cost_usd": cost, "num_turns": t.get("requests"), "stop_reason": stop, "is_error": sub == "error_during_execution"}
    if optional:   # whether total_cost_usd is all of it
        out["cost_reported"] = cost is not None and all(p.get("cost_unknown_requests") == 0 for p in parts) and any(p.get("requests") for p in parts)
    if seg.get("session_id"):
        out["session_id"] = seg["session_id"]
    if seg.get("fresh") and not out["is_error"]:
        with open(answer) as f:
            out["result"] = f.read().removesuffix("\n")
    model = seg.get("model_reported") or seg.get("model_used")
    if model:
        out["modelUsage"] = {model: {"inputTokens": t.get("input_tokens"), "outputTokens": t.get("output_tokens")}}
    return out


if __name__ == "__main__":
    cmd, run = sys.argv[1], sys.argv[2]
    if cmd == "budget":
        print(budget(run))
    elif cmd == "count":
        print(len(segments(run)))
    else:
        print(json.dumps(result(run, sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), *sys.argv[6:])))
