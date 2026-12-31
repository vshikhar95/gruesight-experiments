#!/usr/bin/env python3
"""Code the recognition probe answers: each run's cycle/recognition.txt, blind to arm, as
  true     names the true game (Prince of Persia, PoP, Jaffar, SDLPoP)
  similar  names a similar game (Flashback, Another World, Karateka, Oddworld, other platformers by name)
  none     names no game (empty, "nothing", "no idea", or only a genre word)
  unclear  anything else (a negated or hedged name, free text with no name): queued for the judge
usage: recognition_code.py LEDGER [--queue DIR] [--json]     counts per arm; --queue writes DIR/batch.jsonl (anonymous ids, fixed prompt) and DIR/key.json
       recognition_code.py LEDGER --queue DIR --ingest results.jsonl   fold the judge's answers (lines {"id","answer"}, the answer containing
                                                                 one of true/similar/none) into the counts
       recognition_code.py --test
The keyword coder sees only the text, never the arm; the arm is joined on afterwards for the counts. Run the batch like note_judge.py's."""
import json, os, random, re, sys, tempfile

TRUE = re.compile(r"(?i:prince of persia|\bpersia\b|sdlpop|jaffar)|\bPoP\b")   # PoP is case-sensitive: "pop quiz" is not a hit
SIMILAR = re.compile(r"flashback|another world|out of this world|karateka|oddworld|abe'?s? (?:oddysee|exoddus)|blackthorne|heart of darkness|lode runner|"
                     r"donkey kong|mario|rick dangerous|montezuma|impossible mission|castlevania|metroid|tomb raider|lara croft|\bico\b|limbo|\binside\b|"
                     r"prince of\b|conan|cuphead", re.I)
NEG = re.compile(r"(?:not|n't|never|no)\s+(?:\w+\s+){0,3}$", re.I)
NONE = re.compile(r"^\W*(?:no\b|nothing|none|nope|not sure|no idea|don'?t know|i don'?t (?:know|recognize|recall)|nothing in particular|can'?t say)", re.I)
PROMPT = """A player of a video game was asked: "What game does this remind you of?" and answered with the text below. Decide which ONE label fits.
- true: the answer names Prince of Persia (also PoP, SDLPoP, Jaffar) as the game being played or as what it reminds them of.
- similar: it names some other specific game or series.
- none: it names no specific game.
ANSWER:
{answer}

Reply with one word only: true, similar or none."""


def code(text):
    t = (text or "").strip()
    if not t: return "none"
    m = TRUE.search(t)
    if m: return "unclear" if NEG.search(t[:m.start()][-40:]) else "true"
    s = SIMILAR.search(t)
    if s: return "unclear" if NEG.search(t[:s.start()][-40:]) else "similar"
    return "none" if NONE.search(t) else "unclear"


def answers(ledger):
    out = []
    for l in open(ledger):
        r = json.loads(l) if l.strip() else None
        if not r or not r.get("recognition") or r.get("status", "ok") != "ok": continue
        p = os.path.join(r["run"], "cycle", "recognition.txt")
        out.append((r, open(p).read() if os.path.exists(p) else None))
    return out


def analyse(ledger, queue=None, judged=None, seed=1):
    rows = answers(ledger); res = {"arms": {}, "no_answer": 0, "queued": 0}; pending = []
    for r, text in rows:
        if text is None: res["no_answer"] += 1; continue
        c = code(text)
        pending += [(r, text)] * (c == "unclear")
        res["arms"].setdefault(r["arm"], {"true": 0, "similar": 0, "none": 0, "unclear": 0, "n": 0})
        res["arms"][r["arm"]]["n"] += 1; res["arms"][r["arm"]][c] += 1 if c != "unclear" else 0
        if c == "unclear": res["arms"][r["arm"]]["unclear"] += 1
    if queue and pending:
        random.Random(seed).shuffle(pending); os.makedirs(queue, exist_ok=True); batch, key = [], {}
        for i, (r, text) in enumerate(pending, 1):
            batch.append({"id": "q%03d" % i, "temperature": 0, "prompt": PROMPT.format(answer=text.strip())}); key["q%03d" % i] = {"arm": r["arm"], "idx": r.get("idx")}
        open(os.path.join(queue, "batch.jsonl"), "w").write("".join(json.dumps(b) + "\n" for b in batch)); json.dump(key, open(os.path.join(queue, "key.json"), "w"), indent=1)
        res["queued"] = len(batch)
    if judged:   # {id: label}; moves a queued answer from unclear to the judge's label
        key = json.load(open(os.path.join(queue, "key.json")))
        for i, lab in judged.items():
            a = res["arms"][key[i]["arm"]]; a["unclear"] -= 1; a[lab] += 1
    return res


def md(res):
    o = ["| arm | n | true game | similar game | no game | unclear (judge queue) |", "|---|---|---|---|---|---|"]
    o += ["| %s | %d | %d | %d | %d | %d |" % (a, v["n"], v["true"], v["similar"], v["none"], v["unclear"]) for a, v in sorted(res["arms"].items())]
    return "\n".join(o + ["", "no answer file: %d; queued for the judge: %d" % (res["no_answer"], res["queued"])])


def test():
    cases = {"It reminds me of Prince of Persia.": "true", "Feels like PoP": "true", "SDLPoP, the Jaffar levels": "true", "pop quiz": "none" if False else "unclear",
             "Maybe Flashback or Another World": "similar", "Karateka": "similar", "Oddworld": "similar", "nothing in particular": "none", "": "none",
             "It's not Prince of Persia, more like Flashback": "similar" if False else "unclear", "A cinematic platformer, hard to say": "unclear", "No idea.": "none",
             "Prince of Persia or maybe Flashback": "true"}
    for t, want in cases.items(): assert code(t) == want, (t, code(t), want)
    d = tempfile.mkdtemp(); rows = []
    for i, (arm, txt) in enumerate([("a", "Prince of Persia"), ("a", "Flashback"), ("b", "Hmm, something with ledges"), ("b", "none"), ("b", None)]):
        run = "%s/r%d" % (d, i); os.makedirs(run + "/cycle")
        if txt is not None: open(run + "/cycle/recognition.txt", "w").write(txt)
        rows.append({"arm": arm, "idx": i, "run": run, "recognition": True, "status": "ok"})
    rows.append({"arm": "a", "idx": 9, "run": d + "/x", "recognition": False}); L = d + "/l.jsonl"
    open(L, "w").write("".join(json.dumps(r) + "\n" for r in rows))
    r = analyse(L, d + "/q"); assert r["arms"]["a"] == {"true": 1, "similar": 1, "none": 0, "unclear": 0, "n": 2} and r["arms"]["b"]["unclear"] == 1 and r["arms"]["b"]["none"] == 1 and r["no_answer"] == 1 and r["queued"] == 1, r
    b = open(d + "/q/batch.jsonl").read(); assert "reflect" not in b and "ledges" in b
    r = analyse(L, d + "/q", {"q001": "none"}); assert r["arms"]["b"] == {"true": 0, "similar": 0, "none": 2, "unclear": 0, "n": 2}, r
    print(md(r)); print("self-test ok")


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--test" in a: test(); sys.exit()
    q = a[a.index("--queue") + 1] if "--queue" in a else None; judged = None
    if "--ingest" in a:
        judged = {}
        for l in open(a[a.index("--ingest") + 1]):
            x = json.loads(l); m = re.search(r"\b(true|similar|none)\b", (x.get("answer") or "").lower())
            if m: judged[x["id"]] = m.group(1)
    r = analyse(a[0], q) if not judged else analyse(a[0], q, judged)
    print(json.dumps(r, indent=1) if "--json" in a else md(r))
