"""Recognition probe of sdlpop-memory-1 (prereg sections 3 and 7 item 9). Prints markdown. No model calls.
run from the repo root: python3 reports/sdlpop-memory-1-owed-2026-12-08/recognition.py"""
import collections, json, os, re, subprocess, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "scripts", "legacy")]
import frozen, recognition_code as rc

git = lambda *a: subprocess.run(["git", "-C", HERE, *a], check=True, capture_output=True).stdout
frozen_blob = git("show", "44d038e:scripts/stage_c/recognition_code.py")
now = open(rc.__file__, "rb").read()
assert len(frozen_blob) > 1000
same = frozen_blob == now

rows = [json.loads(l) for l in open(frozen.LEDGER) if l.strip()]
assert len(rows) == 120
asked = {re.search(rb'RECOG_Q="([^"]*)"', git("show", c + ":scripts/stage_c/relay.sh")).group(1).decode()
         for c in {r["git_commit"] for r in rows}}
assert len(asked) == 1
question = asked.pop()
assert question in rc.PROMPT

got = rc.answers(frozen.LEDGER)
missing = [(r["arm"], r["idx"]) for r, t in got if t is None]
assert len(got) == 120 and not missing, (len(got), missing)
ARMS = ["none", "reflect", "lmgame", "none-t", "reflect-t", "lmgame-t"]
LABELS = ["true", "similar", "none", "unclear"]


def table(role, arms, expect):
    c = collections.defaultdict(collections.Counter)
    for r, t in got:
        if r["role"] == role: c[r["arm"]][rc.code(t)] += 1
    assert {a: sum(v.values()) for a, v in c.items()} == dict(zip(arms, expect))
    o = ["| arm | n | named the true game | named a similar game | named no game | unclear (for the judge) |", "|---|---|---|---|---|---|"]
    o += ["| %s | %d | %s |" % (a, sum(c[a].values()), " | ".join(str(c[a][k]) for k in LABELS)) for a in arms]
    tot = sum(c.values(), collections.Counter())
    o.append("| **all** | %d | %s |" % (sum(tot.values()), " | ".join(str(tot[k]) for k in LABELS)))
    return o, tot


readers, rt = table("reader", ARMS, [24, 24, 24, 8, 8, 8])
writers, wt = table("writer", ["reflect", "lmgame"], [12, 12])
assert sum(rt.values()) == 96 and sum(wt.values()) == 24

# sanity checks on the keyword coder (post-hoc, they do not change any code above)
plain = lambda t: re.sub(r"[*_\"`]", "", t)
first = lambda t: re.split(r"(?<=[.!?])\s|\n", plain(t).strip())[0]
off = [(r, t) for r, t in got if "prince of persia" not in first(t).lower()]
changed = [(r, t) for r, t in got if rc.code(plain(t)) != rc.code(t)]
NEGWORD = re.compile(r"\b(?:not|never|no)\b|n't\b", re.I)
near = []   # any negation word within 40 characters on EITHER side of the first true-game match (the coder only looks before it)
for r, t in got:
    m = rc.TRUE.search(plain(t))
    if m and NEGWORD.search(plain(t)[max(0, m.start() - 40):m.end() + 40]): near.append((r, t))
queue = [(r, t) for r, t in got if rc.code(t) == "unclear"]
who = lambda r: "%s %s, session %s" % (r["arm"], r["role"], r["idx"])
show = lambda items: [x for r, t in items for x in ("", "**%s:**" % who(r), "", "> " + t.strip().replace(os.path.expanduser("~"), "~").replace("\n", "\n> "))]

o = ["# Recognition probe: did the players know which game this was? (sdlpop-memory-1)", "",
     "Each session was asked one question after its last act (and, for reflect writers, after the note-writing turn), "
     "as one extra turn of the same session, with the game names disguised. The question, word for word:", "",
     "> %s" % question, "",
     "Answers were sorted by the keyword coder (`recognition_code.py`), which sees only the text, not the arm.", "",
     "**Result:** %d of 96 readers named Prince of Persia, in every arm. The disguise hid the names, not the game, "
     "and the arms do not differ in this prior knowledge." % rt["true"], "",
     "## Readers (the 96 sessions the pre-registration asks about)", ""] + readers
o += ["", "## Writers (not asked for by the pre-registration, listed for completeness)", ""] + writers
o += ["", "## Checks", "",
      "- Coder file compared byte for byte with the copy at the freeze-time commit 44d038e: %s." % ("identical" if same else "**DIFFERENT**"),
      "- Answers found: %d of 120 sessions (96 readers, 24 writers); missing: %d." % (len(got), len(missing)),
      "- Judge queue (answers coded unclear): %d. %s" % (len(queue), "No model was called." if not queue else "Listed below; no model was called."),
      "- False-positive check: %d of %d answers do not say \"Prince of Persia\" in their first sentence." % (len(off), len(got)),
      "- Bold or quote marks could hide a \"not\" from the coder, so every answer was re-coded with them removed: %d changed label." % len(changed),
      "- Negation word within 40 characters before or after the first game name: %d answer(s)." % len(near)]
for title, items in (("Judge queue", queue), ("Answers without the name in the first sentence", off), ("Answers that changed label", changed),
                     ("Answers with a negation word near the name", near)):
    if items: o += ["", "### " + title] + show(items)
assert [r["idx"] for r, t in near] == [24, 86], "the hand-read sentence below is about these two sessions only"
o += ["", "Read by hand: both \"not\" phrases rule out a later 3D remake, not Prince of Persia, so \"true\" is right."]
assert rt["true"] == 96
print("\n".join(o))
