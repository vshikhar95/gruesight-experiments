#!/usr/bin/env python3
"""Per-cycle integrity verdict and cost (stdlib only), used by the relay's ledger row.
usage: cycle_status.py <run> <arm> <cid> <ingest_rc> <replay_rc> <player>   -> one JSON line (what the driver ledger holds)
        python3 cycle_status.py --test

status: ok | unknown_model (claude.json missing, empty, truncated or without modelUsage: the player is unproven)
        | INVALID_model (a model other than the player ran, e.g. an advisor) | INVALID_replay | INVALID_ingest
        | INVALID_adapter (the trace's run_end reason is adapter_error; only when the rest would be ok). every other reason is ok.
analyze.py keeps only status == ok (a row without a status is a pre-guard ledger row and counts as ok).
cost: OTel cost_usd summed over model_request lines of agent.jsonl when ingest succeeded and found some, else claude.json's
total_cost_usd, else None (src "missing"): never 0 for an unknown cost.
models_of, total_of, claude_json and cost_of take a claude JSON file (a run dir means its cycle/claude.json). row() also folds in the
resumed turns (cycle/claude-reflect.json, claude-recognition.json): their models must be a subset of the player's, and their costs are
cumulative diffs (spec 4.4): reflect_cost = reflect total - play total, recognition_cost = its total - the previous turn's."""
import json, os, sys, tempfile


# the run_end reasons the store writes: goal_reached, lost, tick_budget and step_budget (the normal ends), player_stuck, turn_cap, closed_by_harness and quit are not failures of the run; only the adapter dying is
ADAPTER_ENDS = ("adapter_error", "adapter_failed")


def _file(x):
    """A claude JSON file; a run dir stands for its cycle/claude.json (cycle.sh, metrics.py)."""
    return os.path.join(x, "cycle", "claude.json") if os.path.isdir(x) else x


def claude_json(path):
    """The claude JSON file's object, or None when missing, empty, truncated or not an object."""
    try:
        d = json.load(open(_file(path)))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def models_of(path):
    d = claude_json(path)
    mu = d.get("modelUsage") if d else None
    return sorted(mu) if isinstance(mu, dict) else []


def total_of(path):
    """total_cost_usd of a claude JSON file (cumulative over a resumed session), or None."""
    d = claude_json(path)
    c = d.get("total_cost_usd") if d else None
    return c if isinstance(c, (int, float)) and not isinstance(c, bool) else None


def model_matches(want, got, connector="claude-cli"):
    """The one model rule (relay modelcheck, status_of, exp_verify.model_ok). claude-cli keeps the legacy substring rule (`want` in the reported id). Every other connector compares normalised
    ids for equality: lowercase, a trailing `:free` and `:latest` dropped from both sides (OpenRouter echoes `x` for `x:free`; Ollama echoes `llama3.2:latest` for `llama3.2`), so `llama3.2`
    does not match `llama3.2-vision`. An empty `want` matches nothing."""
    if not want or not isinstance(got, str):
        return False
    if connector == "claude-cli":
        return want in got
    norm = lambda s: s.lower().removesuffix(":latest").removesuffix(":free")
    return norm(want) == norm(got)


def status_of(models, want, replay_rc=0, ingest_rc=0, connector="claude-cli"):
    if not models or None in models:
        return "unknown_model"
    if not all(model_matches(want, m, connector) for m in models):
        return "INVALID_model"
    if int(replay_rc) != 0:
        return "INVALID_replay"
    if int(ingest_rc) != 0:
        return "INVALID_ingest"
    return "ok"


def end_reason(run):
    """The last run_end event's reason in trace.jsonl, or None when there is none or the file is unreadable."""
    reason = None
    try:
        for l in open(os.path.join(run, "trace.jsonl")):
            if '"run_end"' in l:
                try:
                    v = json.loads(l)
                except ValueError:
                    continue
                if v.get("kind") == "run_end":
                    reason = (v.get("data") or {}).get("reason")
    except OSError:
        pass
    return reason


def cost_of(run, ingest_rc=0, claude=None):
    """(cost, src): OTel when ingest worked, else the claude JSON file's total (default: the run's cycle/claude.json)."""
    cost = None
    if int(ingest_rc) == 0:
        try:
            reqs = [json.loads(l) for l in open(os.path.join(run, "agent.jsonl")) if '"model_request"' in l]
            cost = sum(r.get("cost_usd") or 0 for r in reqs) if reqs else None
        except (OSError, ValueError):
            cost = None
    if cost:
        return cost, "otel"
    c = total_of(claude or run)
    if c is not None:
        return c, "claude.json"
    return None, "missing"


def resumed(run, reflect, reflect_launched, recog, recog_launched):
    """The resumed turns' fields (spec 4.4). A resume's total_cost_usd is cumulative, so each turn's cost is its total minus the
    previous turn's total (play -> reflect -> recognition); unknown (None) when either side is unknown or the diff is negative.
    reflect_ok / recognition_ok: the JSON exists (a max-turns stop counts) / and it holds an answer."""
    cyc = os.path.join(run, "cycle")
    out = {"reflect": bool(reflect), "recognition": bool(recog)}
    prev = total_of(os.path.join(cyc, "claude.json"))

    def part(name, fname, launched):
        nonlocal prev
        f = os.path.join(cyc, fname)
        d = claude_json(f)
        raw = total_of(f)
        if launched:
            cost = round(raw - prev, 9) if raw is not None and prev is not None and raw >= prev else None
            src = "claude.json" if cost is not None else "missing"
            prev = raw   # None when this turn's total is unknown: the next diff is unknown too
        else:
            cost, src = 0.0, "not_launched"
        out.update({name + "_ok": d is not None, name + "_cost": cost, name + "_cost_raw": raw, name + "_cost_src": src,
                    name + "_model": ",".join(models_of(f)) or None})
        if name == "reflect":
            out["reflect_turns"] = d.get("num_turns") if d else None
        else:
            out["recognition_ok"] = isinstance(d, dict) and bool(str(d.get("result") or "").strip())
    if reflect:
        part("reflect", "claude-reflect.json", reflect_launched)
    if recog:
        part("recognition", "claude-recognition.json", recog_launched)
    return out


def row(run, arm, cid, irc, rrc, want, reflect=None, reflect_launched=False, recog=None, recog_launched=False, connector="claude-cli"):
    """status folds in the resumed turns' models: each of their JSON files that exists must list only `want` (a resume can't change the model)."""
    models = models_of(run)
    allm = list(models) or [None]
    for f in ("claude-reflect.json", "claude-recognition.json"):
        p = os.path.join(run, "cycle", f)
        if os.path.exists(p):
            allm += models_of(p) or [None]
    cost, src = cost_of(run, irc)
    status = status_of(allm, want, rrc, irc, connector)
    er = end_reason(run)
    if status == "ok" and er in ADAPTER_ENDS:
        status = "INVALID_adapter"
    r = {"arm": arm, "cid": cid, "run": run, "cost": cost, "cost_src": src, "ingest_rc": int(irc), "replay_rc": int(rrc),
         "models": models, "status": status}
    if reflect is not None or recog is not None:   # the relay always says; cycle.sh rows keep their old shape
        r.update(resumed(run, reflect, reflect_launched, recog, recog_launched))
    return r


def _test():
    def mk(claude=None, agent=None, end=None):
        d = tempfile.mkdtemp()
        os.makedirs(d + "/cycle")
        if end is not None:
            open(d + "/trace.jsonl", "w").write('{"type": "header"}\n' + json.dumps({"type": "event", "tick": 9, "kind": "run_end", "data": {"reason": end}}) + "\n")
        if claude is not None:
            open(d + "/cycle/claude.json", "w").write(claude)
        if agent is not None:
            open(d + "/agent.jsonl", "w").write(agent)
        return d
    ok = json.dumps({"modelUsage": {"claude-haiku-5-5": {}}, "total_cost_usd": 0.5})
    req = '{"kind": "model_request", "cost_usd": 0.25}\n'
    r = lambda d, **k: row(d, "N", "1", k.get("irc", 0), k.get("rrc", 0), k.get("want", "haiku"))
    cases = [  # (name, run, expected status, expected cost, expected src)
        ("ok", mk(ok, req * 2), "ok", 0.5, "otel"),
        ("advisor", mk(json.dumps({"modelUsage": {"claude-haiku-5-5": {}, "claude-fable-5-2": {}}, "total_cost_usd": 1}), req), "INVALID_model", 0.25, "otel"),
        ("missing claude.json", mk(None, req), "unknown_model", 0.25, "otel"),
        ("empty claude.json", mk("", req), "unknown_model", 0.25, "otel"),
        ("truncated claude.json", mk(ok[:30], req), "unknown_model", 0.25, "otel"),
        ("not an object", mk("[]", req), "unknown_model", 0.25, "otel"),
        ("no modelUsage", mk('{"is_error": true}', req), "unknown_model", 0.25, "otel"),
        ("modelUsage null", mk('{"modelUsage": null}', req), "unknown_model", 0.25, "otel"),
        ("no agent.jsonl: claude.json cost", mk(ok), "ok", 0.5, "claude.json"),
        ("empty agent.jsonl", mk(ok, ""), "ok", 0.5, "claude.json"),
        ("no cost anywhere is None, not 0", mk('{"modelUsage": {"claude-haiku-5-5": {}}}', ""), "ok", None, "missing"),
        ("both missing", mk(None, None), "unknown_model", None, "missing"),
    ]
    for name, d, st, cost, src in cases:
        got = r(d)
        assert (got["status"], got["cost"], got["cost_src"]) == (st, cost, src), (name, got)
    for er in ("quit", "step_budget", "turn_cap", "closed_by_harness", "goal_reached", "lost", "tick_budget", "player_stuck"):
        assert r(mk(ok, req, er))["status"] == "ok", er
    assert r(mk(ok, req, "adapter_error"))["status"] == "INVALID_adapter"
    assert r(mk(ok, req, "adapter_error"), rrc=1)["status"] == "INVALID_replay", "adapter only when otherwise ok"
    assert r(mk(None, req, "adapter_error"))["status"] == "unknown_model"
    assert r(mk(ok, req), rrc=1)["status"] == "INVALID_replay"
    assert r(mk(ok, req), irc=1)["status"] == "INVALID_ingest"
    assert r(mk(ok, req), irc=1)["cost"] == 0.5, "a failed ingest's partial agent.jsonl is not trusted for cost"
    assert r(mk(ok, req), want="sonnet")["status"] == "INVALID_model"
    # files and the resumed turns
    d = mk(ok, req)
    assert models_of(d + "/cycle/claude.json") == models_of(d) == ["claude-haiku-5-5"] and total_of(d + "/cycle/claude.json") == 0.5
    w = lambda f, s: open(d + "/cycle/" + f, "w").write(s)
    rj = lambda m, c: json.dumps({"modelUsage": {m: {}}, "total_cost_usd": c, "num_turns": 3, "result": "Prince of Persia"})
    w("claude-reflect.json", rj("claude-haiku-5-5", 0.75))
    w("claude-recognition.json", rj("claude-haiku-5-5", 0.8))
    x = row(d, "N", "1", 0, 0, "haiku", True, True, True, True)
    assert x["status"] == "ok" and x["reflect_ok"] is True and abs(x["reflect_cost"] - 0.25) < 1e-9 and x["reflect_cost_raw"] == 0.75
    assert abs(x["recognition_cost"] - 0.05) < 1e-9 and x["recognition_ok"] is True and x["reflect_turns"] == 3 and x["reflect_model"] == "claude-haiku-5-5"
    w("claude-reflect.json", rj("claude-fable-5-2", 0.75))
    assert row(d, "N", "1", 0, 0, "haiku", True, True)["status"] == "INVALID_model", "a bad reflect model folds into status"
    w("claude-reflect.json", '{"subtype": "error_max_turns", "is_error": true, "total_cost_usd": 0.75}')
    x = row(d, "N", "1", 0, 0, "haiku", True, True)
    assert x["status"] == "unknown_model" and x["reflect_ok"] is True, "a reflect JSON without modelUsage is unproven"
    w("claude-reflect.json", "")
    x = row(d, "N", "1", 0, 0, "haiku", True, True)
    assert x["reflect_ok"] is False and x["reflect_cost"] is None and x["reflect_cost_src"] == "missing", "launched, no JSON: cost unknown"
    x = row(d, "N", "1", 0, 0, "haiku", True, False)
    assert x["reflect_ok"] is False and x["reflect_cost"] == 0.0 and x["reflect_cost_src"] == "not_launched"
    w("claude-reflect.json", rj("claude-haiku-5-5", 0.4))
    assert row(d, "N", "1", 0, 0, "haiku", True, True)["reflect_cost"] is None, "a total below the play total is not a cumulative diff"
    os.remove(d + "/cycle/claude-reflect.json")
    x = row(d, "N", "1", 0, 0, "haiku", True, True, True, True)
    assert x["recognition_cost"] is None, "the previous turn's total is unknown, so is the diff"
    print("cycle_status: %d cases ok" % (len(cases) + 8 + 11))


if __name__ == "__main__":
    if sys.argv[1:] == ["--test"]:
        _test()
    else:
        run, arm, cid, irc, rrc, want = sys.argv[1:7]
        print(json.dumps(row(run, arm, cid, irc, rrc, want)))
