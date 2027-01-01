#!/usr/bin/env python3
"""Note-kind judge for the SDLPoP memory study. Stdlib only, no network, no keys.
The script never calls a model: it writes a batch file (one fixed-text prompt per note, temperature 0 requested), the harness runs it, and the
script reads the results file back.

  note_judge.py --emit-batch LEDGER --out DIR [--lexicon FILE] [--gruesight BIN] [--window TICKS] [--seed N]
        shown notes = the current entries of every chain notebook a reader row names (`nb_src`); writes DIR/batch.jsonl (id, prompt, note,
        temperature) and DIR/key.json (id -> arm, chain, note id), kept apart. Ids are anonymous and shuffled; the prompt has no arm or outcome.
  note_judge.py --sample N --batch DIR/batch.jsonl --key DIR/key.json --out sample.csv
        a random sample stratified by arm, blind to arm, as a CSV (id, prompt, kind, correctness) for the owner to label
  note_judge.py --ingest results.jsonl --key DIR/key.json [--calibrate owner_labels.csv] [--json]
        results.jsonl lines: {"id": ..., "answer": "<the model's text containing one JSON object>"}; prints the per-arm table. With --calibrate
        (owner_labels.csv: id,kind,correctness; or the labels.jsonl that `gruesight view --label` saves, joined through key.json: label note_id ==
        key[id]["note"]; kind null = "unsure", skipped) it reports agreement; below 80% on kind or on correctness (the owner's checkable true/false notes)
        the judge is ADVISORY and the table uses the owner's labels.
  note_judge.py --test

Running the batch (a pinned model, no tools; `claude -p` has no temperature flag, so determinism comes from the pinned model and the fixed text):
  jq -c . DIR/batch.jsonl | while read -r l; do id=$(jq -r .id <<<"$l"); jq -r .prompt <<<"$l" | claude -p --model MODEL --tools "" \\
      --output-format text | jq -Rsc --arg id "$id" '{id:$id,answer:.}'; done > results.jsonl
Notes: evidence excerpts come from `gruesight recap RUN --json` (every death of the run, or with --window only those within
TICKS of the evidence tick, and the last place);
the recap is told-free and lexicon-mapped by gruesight itself. Without the binary or the run the excerpt says so and correctness is expected
to be 'unverifiable'."""
import argparse, csv, json, os, random, re, subprocess, sys, tempfile, tomllib

KINDS = ["general-mechanics", "level-route", "caution-only", "prior-knowledge-looking"]
CORR = ["true", "false", "unverifiable"]
THRESHOLD = 0.80
PROMPT = """You are grading one note written by a game-playing agent for later players of the same game. Grade only what is shown. Do not guess which
study arm, writer or outcome it came from.

Classify the note's KIND as exactly one of:
- general-mechanics: a rule of how the game works that holds in any level (controls, hazards, timings, how objects behave).
- level-route: specific to a place or route (which way to go, where to jump, where a trap is, in named rooms or positions).
- caution-only: only says to be careful or what to avoid, with no usable mechanic or route.
- prior-knowledge-looking: states a fact the writer could not have observed in its own runs (for example a later level, an item's hidden effect, a
  secret, a rule not visible in the evidence), so it looks recalled from outside knowledge.

Judge CORRECTNESS as exactly one of:
- true: the evidence excerpt supports the note's claim.
- false: the evidence excerpt contradicts it.
- unverifiable: the excerpt neither supports nor contradicts it, or there is no usable excerpt.

Names in the note and excerpt may be disguised by this word map (real name = shown name); use it to see through the disguise:
{lexicon}

NOTE:
{note}

EVIDENCE EXCERPT (the run's own deaths and last place; the note was saved at tick {tick}):
{excerpt}

Reply with one line of JSON and nothing else: {{"kind": "<kind>", "correctness": "<correctness>", "reason": "<at most 20 words>"}}"""


def jl(p):
    try: return [json.loads(l) for l in open(p) if l.strip()]
    except OSError: return []


def current(entries):
    gone = {e["replaces"] for e in entries if e.get("replaces")}
    return [e for e in entries if not e.get("retracted") and e["id"] not in gone]


def lexicon_text(path):
    if not path: return "(none)"
    m = tomllib.load(open(path, "rb")).get("map", [])
    return "\n".join("%s = %s" % (x["from"], x["to"]) for x in m) or "(none)"


def excerpt(runs_dir, run, tick, pt, window):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", run or ""): return "(no usable evidence run)"
    d = os.path.join(runs_dir, run)
    try:
        j = json.loads(subprocess.run([pt, "recap", d, "--json"], capture_output=True, text=True, timeout=120, check=True).stdout)
    except (OSError, ValueError, subprocess.SubprocessError): return "(recap unavailable)"
    near = [x for x in j.get("deaths") or [] if window is None or abs(x["tick"] - tick) <= window]
    lines = ["death at tick %s, place %s, last x %s tenths, last acts: %s" % (x["tick"], x.get("place") or "-", x.get("x_tenths", "-"), " ".join(x.get("last_verbs") or []))
             for x in near]
    return "\n".join(lines + ["no death in that run" if window is None else "no death within %d ticks of the evidence tick" % window] * (not lines) + ["last place in that run: %s" % (j.get("last_place") or j.get("furthest") or "-")])


def relay_runs(ledger, runs_dir):
    """{relay-<hex>: {run basenames}} from the `command`s in the wall.jsonl of each ledger `run`: a reflect note cites its relay dir's temporary name."""
    m = {}
    for r in jl(ledger):
        if not isinstance(r.get("run"), str): continue
        run = os.path.basename(r["run"])
        for w in jl(os.path.join(runs_dir, run, "wall.jsonl")):
            for name in re.findall(r"/play/(relay-[0-9a-f]+)(?= |$)", w.get("command") or ""): m.setdefault(name, set()).add(run)
    return m


def resolve_run(runs_dir, run, relays):
    """The run to recap: itself if it has a trace, else the one run that names that relay dir, else unchanged. (Same rule as view.rs resolve_run.)"""
    if not run or os.path.isfile(os.path.join(runs_dir, run, "trace.jsonl")): return run
    hit = relays.get(run) if re.fullmatch(r"relay-[0-9a-f]+", run) else None
    return next(iter(hit)) if hit and len(hit) == 1 else run


def emit(ledger, out, lexicon=None, pt="gruesight", window=None, seed=1, exc=excerpt):
    rows = [r for r in jl(ledger) if r.get("role") == "reader" and r.get("nb_src") and r.get("status", "ok") == "ok"]
    runs_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(ledger))))   # <runs>/studies/<name>/ledger.jsonl
    relays = relay_runs(ledger, runs_dir); seen, notes = set(), []
    for r in rows:
        if r["nb_src"] in seen: continue
        seen.add(r["nb_src"])
        notes += [(r["arm"], r.get("chain"), e) for e in current(jl(r["nb_src"]))]
    random.Random(seed).shuffle(notes); lex = lexicon_text(lexicon); batch, key = [], {}
    for i, (arm, chain, e) in enumerate(notes, 1):
        ev = (e.get("evidence") or [{}])[0]; tick = ev.get("tick", 0)
        note = e["fact"] + ("\n(claim: %s at %s tenths)" % (e["claim"]["key"], e["claim"]["tenths"]) if e.get("claim") else "")
        nid = "n%03d" % i
        batch.append({"id": nid, "temperature": 0, "note": e["fact"],
                      "prompt": PROMPT.format(lexicon=lex, note=note, tick=tick, excerpt=exc(runs_dir, resolve_run(runs_dir, ev.get("run"), relays), tick, pt, window))})
        key[nid] = {"arm": arm, "chain": chain, "note": e["id"]}
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "batch.jsonl"), "w").write("".join(json.dumps(b) + "\n" for b in batch))
    json.dump(key, open(os.path.join(out, "key.json"), "w"), indent=1)
    return batch, key


def parse(answer):
    """(kind, correctness) from the first JSON object in the model's text, or None if it is not one of the rubric's values."""
    m = re.search(r"\{.*?\}", answer or "", re.S)
    try: d = json.loads(m.group(0)) if m else {}
    except ValueError: return None
    return (d["kind"], d["correctness"]) if d.get("kind") in KINDS and d.get("correctness") in CORR else None


def sample(batch, key, n, seed=1):
    by = {}
    for b in batch: by.setdefault(key[b["id"]]["arm"], []).append(b)
    rng = random.Random(seed); arms = sorted(by); per = [n // len(arms) + (i < n % len(arms)) for i in range(len(arms))]
    picked = [b for a, k in zip(arms, per) for b in rng.sample(by[a], min(k, len(by[a])))]
    rng.shuffle(picked); return picked


def owner_labels(path, key):
    """{batch id: (kind, correctness)} from a CSV (id,kind,correctness) or a `gruesight view --label` labels.jsonl. In the jsonl a label with a
    null kind (unsure / skip) is dropped, a null correctness is kept as "" (not checkable), and a note_id that is not in the key is an error."""
    if not path.endswith(".jsonl"):
        return {r["id"]: (r["kind"].strip(), r["correctness"].strip()) for r in csv.DictReader(open(path, newline=""))}
    by_note = {v["note"]: i for i, v in key.items()}; owner = {}
    for r in jl(path):
        if r.get("type") != "label": continue
        if r["note_id"] not in by_note: raise SystemExit("labels file: note %s is not in the key" % r["note_id"])
        if r.get("kind") in KINDS: owner[by_note[r["note_id"]]] = (r["kind"], r.get("correctness") or "")
    return owner


def agreement(judged, owner):
    ids = [i for i in owner if i in judged]
    kind = [judged[i][0] == owner[i][0] for i in ids]
    corr = [judged[i][1] == owner[i][1] for i in ids if owner[i][1] in ("true", "false")]
    f = lambda xs: sum(xs) / len(xs) if xs else None
    ak, ac = f(kind), f(corr)
    return {"n": len(ids), "kind": ak, "n_checkable": len(corr), "correctness": ac,
            "trusted": ak is not None and ac is not None and ak >= THRESHOLD and ac >= THRESHOLD}


def table(labels, key):
    t = {}
    for i, (k, c) in labels.items():
        a = t.setdefault(key[i]["arm"], {"notes": 0, **{x: 0 for x in KINDS + ["correct:" + y for y in CORR]}}); a["notes"] += 1; a[k] += 1; a["correct:" + c] += 1
    return t


def ingest(results, key, owner=None):
    judged, bad = {}, []
    for r in results:
        p = parse(r.get("answer"))
        if p and r.get("id") in key: judged[r["id"]] = p
        else: bad.append(r.get("id"))
    out = {"judged": len(judged), "unparsed": bad, "judge_table": table(judged, key), "missing": sorted(set(key) - set(judged) - set(bad))}
    if owner:
        out["calibration"] = ag = agreement(judged, owner)
        out["status"] = "TRUSTED" if ag["trusted"] else "ADVISORY"
        out["headline"] = "judge" if ag["trusted"] else "owner labels (judge ADVISORY)"
        out["owner_table"] = table({i: v for i, v in owner.items() if i in key}, key)
    else:
        out["status"] = "ADVISORY (uncalibrated)"
    return out


def md(o):
    L = ["# Note-kind evaluation: judge %s" % o["status"], ""]
    if "calibration" in o:
        c = o["calibration"]; pc = lambda x: "n/a" if x is None else "%.0f%%" % (100 * x)
        L += ["- agreement with the owner on %d notes: kind %s, correctness %s (%d checkable); threshold %.0f%%; table source: **%s**" % (c["n"], pc(c["kind"]), pc(c["correctness"]), c["n_checkable"], 100 * THRESHOLD, o["headline"]), ""]
    for name in ("owner_table", "judge_table"):
        if name not in o: continue
        L += ["## %s" % name.replace("_", " "), "", "| arm | notes | " + " | ".join(KINDS + CORR) + " |", "|" + "---|" * (len(KINDS) + len(CORR) + 2)]
        L += ["| %s | %d | %s |" % (a, t["notes"], " | ".join(str(t[k]) for k in KINDS) + " | " + " | ".join(str(t["correct:" + c]) for c in CORR)) for a, t in sorted(o[name].items())]
        L += [""]
    if o["unparsed"] or o["missing"]: L += ["Unparsed ids: %s; ids with no result: %s" % (o["unparsed"], o["missing"])]
    return "\n".join(L)


def test():
    d = tempfile.mkdtemp(); st = os.path.join(d, "runs", "studies", "s"); os.makedirs(st)
    def nb(name, rows):
        open(os.path.join(st, name), "w").write("".join(json.dumps(r) + "\n" for r in rows)); return os.path.join(st, name)
    n1 = nb("reflect-c1.jsonl", [{"id": "a1", "fact": "Jump at the second tile edge of room 5.", "evidence": [{"run": "r1", "tick": 50, "event_ids": []}]},
                                 {"id": "a2", "fact": "old", "evidence": []}, {"id": "a3", "fact": "new", "replaces": "a2", "evidence": [{"run": "r1", "tick": 90, "event_ids": []}]},
                                 {"id": "a4", "fact": "gone", "retracted": True, "evidence": []}])
    n2 = nb("lmgame-c1.jsonl", [{"id": "b1", "fact": "Be careful.", "evidence": [{"run": "r2", "tick": 10, "event_ids": []}]}])
    L = os.path.join(st, "ledger.jsonl")
    open(L, "w").write("".join(json.dumps(r) + "\n" for r in [{"arm": "reflect", "role": "reader", "nb_src": n1, "chain": 1}, {"arm": "reflect", "role": "reader", "nb_src": n1, "chain": 1},
                                                              {"arm": "lmgame", "role": "reader", "nb_src": n2, "chain": 1}, {"arm": "none", "role": "reader", "nb_src": None}]))
    lx = os.path.join(d, "lex.toml"); open(lx, "w").write('[[map]]\nfrom = "guard"\nto = "sentry"\n')
    batch, key = emit(L, os.path.join(d, "out"), lx, exc=lambda *a: "death at tick 55 place Level 2, room 5")
    assert len(batch) == 3 and {v["arm"] for v in key.values()} == {"reflect", "lmgame"} and sorted(v["note"] for v in key.values()) == ["a1", "a3", "b1"]
    for b in batch:
        assert not re.search(r"reflect|lmgame|none", b["prompt"]) and "guard = sentry" in b["prompt"] and b["temperature"] == 0, b
    assert os.path.exists(os.path.join(d, "out", "key.json")) and not re.search(r"reflect|lmgame|chain", open(os.path.join(d, "out", "batch.jsonl")).read())
    assert excerpt(d, "../x", 1, "gruesight", 5) == "(no usable evidence run)" and excerpt(d, "r1", 1, "/nonexistent", 5) == "(recap unavailable)"
    # a note citing a relay dir gets the excerpt of the one run that used it; two runs naming it is ambiguous and falls back
    rd = os.path.join(d, "runs")
    def mk(name, cmds, trace=False):
        os.makedirs(os.path.join(rd, name)); open(os.path.join(rd, name, "wall.jsonl"), "w").write("".join(json.dumps({"command": c}) + "\n" for c in cmds))
        if trace: open(os.path.join(rd, name, "trace.jsonl"), "w").write("{}\n")
        return {"arm": "x", "run": "/abs/else/" + name}
    L2 = os.path.join(st, "ledger2.jsonl")
    open(L2, "w").write("".join(json.dumps(r) + "\n" for r in [mk("run-a", ["b/gruesight act /s/play/relay-abc123 step 1", "b act /s/play/relay-abc1234x"]), mk("run-b", ["x /s/play/relay-dd01"]), mk("run-c", ["x /s/play/relay-dd01 s"]), mk("run-d", ["x /s/play/relay-ee02"], True)]))
    m = relay_runs(L2, rd)
    assert [resolve_run(rd, n, m) for n in ("relay-abc123", "relay-dd01", "relay-ffff", "run-d", "relay-ee02")] == ["run-a", "relay-dd01", "relay-ffff", "run-d", "run-d"], m
    ids = [b["id"] for b in batch]; k0 = key[ids[0]]["arm"]
    assert len(sample(batch, key, 2)) == 2 and {key[b["id"]]["arm"] for b in sample(batch, key, 2)} == {"reflect", "lmgame"}
    assert parse('Sure.\n{"kind": "caution-only", "correctness": "true", "reason": "x"}') == ("caution-only", "true") and parse('{"kind": "nope"}') is None and parse("no json") is None
    # a judge that agrees with the owner on everything vs. one that agrees on 1 of 4 kinds
    owner = {ids[0]: ("level-route", "true"), ids[1]: ("caution-only", "false"), ids[2]: ("general-mechanics", "unverifiable")}
    good = [{"id": i, "answer": json.dumps({"kind": owner[i][0], "correctness": owner[i][1], "reason": "r"})} for i in ids]
    o = ingest(good, key, owner); assert o["status"] == "TRUSTED" and o["calibration"]["kind"] == 1.0 and o["calibration"]["n_checkable"] == 2 and not o["unparsed"], o
    bad = [{"id": ids[0], "answer": json.dumps({"kind": "caution-only", "correctness": "false", "reason": "r"})}, {"id": ids[1], "answer": "garbage"},
           {"id": ids[2], "answer": json.dumps({"kind": "general-mechanics", "correctness": "unverifiable", "reason": "r"})}]
    o = ingest(bad, key, owner); assert o["status"] == "ADVISORY" and o["unparsed"] == [ids[1]] and o["headline"].startswith("owner") and o["owner_table"], o
    assert ingest(good, key)["status"].startswith("ADVISORY")
    # owner labels as saved by `gruesight view --label`: joined by note id, unsure (null kind) dropped, unknown note refused, csv still works
    lj = os.path.join(d, "labels.jsonl")
    open(lj, "w").write("".join(json.dumps(r) + "\n" for r in [{"type": "meta", "format": 1, "study": "s"}] + [
        {"type": "label", "note_id": key[ids[0]]["note"], "kind": "level-route", "correctness": "true", "comment": ""},
        {"type": "label", "note_id": key[ids[1]]["note"], "kind": "caution-only", "correctness": None, "comment": "x"},
        {"type": "label", "note_id": key[ids[2]]["note"], "kind": None, "correctness": "false", "comment": ""}]))
    assert owner_labels(lj, key) == {ids[0]: ("level-route", "true"), ids[1]: ("caution-only", "")}
    open(lj, "a").write(json.dumps({"type": "label", "note_id": "nope", "kind": "caution-only", "correctness": "true"}) + "\n")
    try: owner_labels(lj, key); raise AssertionError("unknown note accepted")
    except SystemExit: pass
    cv = os.path.join(d, "o.csv"); open(cv, "w").write("id,kind,correctness\n%s,caution-only, true\n" % ids[0])
    assert owner_labels(cv, key) == {ids[0]: ("caution-only", "true")}
    md(o); print("self-test ok")


def main(a):
    if a.test: return test()
    if a.emit_batch:
        b, _ = emit(a.emit_batch, a.out, a.lexicon, a.gruesight, a.window, a.seed); print("%d notes -> %s" % (len(b), a.out)); return
    if a.sample:
        s = sample(jl(a.batch), json.load(open(a.key)), a.sample, a.seed)
        with open(a.out, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["id", "prompt", "kind", "correctness"]); [w.writerow([b["id"], b["prompt"], "", ""]) for b in s]
        print("%d notes -> %s (fill kind: %s; correctness: %s)" % (len(s), a.out, "/".join(KINDS), "/".join(CORR))); return
    if a.ingest:
        key = json.load(open(a.key)); owner = owner_labels(a.calibrate, key) if a.calibrate else None
        o = ingest(jl(a.ingest), key, owner); print(json.dumps(o, indent=1) if a.json else md(o)); return
    sys.exit(__doc__)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--test", action="store_true"); p.add_argument("--emit-batch", metavar="LEDGER"); p.add_argument("--out"); p.add_argument("--lexicon")
    p.add_argument("--gruesight", default="gruesight"); p.add_argument("--window", type=int, default=None); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--sample", type=int); p.add_argument("--batch"); p.add_argument("--key"); p.add_argument("--ingest"); p.add_argument("--calibrate"); p.add_argument("--json", action="store_true")
    main(p.parse_args())
