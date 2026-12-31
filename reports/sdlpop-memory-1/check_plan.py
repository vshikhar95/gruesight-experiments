#!/usr/bin/env python3
"""Plan check for the study kit: python3 -I reports/sdlpop-memory-1/check_plan.py. Asserts counts against the manifest (not just non-empty)
and prints the balance tables. Reads plan.jsonl beside this file."""
import collections, json, os, sys
here = os.path.dirname(os.path.realpath(__file__))
rows = [json.loads(l) for l in open(here + "/plan.jsonl") if l.strip()]
assert len(rows) == 120, len(rows)
W = [r for r in rows if r["role"] == "writer"]; R = [r for r in rows if r["role"] == "reader"]
assert len(W) == 24 and len(R) == 96 and [r["idx"] for r in rows] == list(range(1, 121))
assert all(r["role"] == "writer" for r in rows[:24]) and all(r["role"] == "reader" for r in rows[24:]), "writers first"
arms = collections.Counter(r["arm"] for r in R)
assert arms == {"none": 24, "reflect": 24, "lmgame": 24, "none-t": 8, "reflect-t": 8, "lmgame-t": 8}, arms
assert collections.Counter((r["arm"], r["chain"]) for r in W) == {(a, c): 2 for a in ("reflect", "lmgame") for c in range(1, 7)}
for a in ("reflect", "lmgame"):
    per = collections.Counter(r["chain"] for r in R if r["arm"] == a)
    assert per == {c: 4 for c in range(1, 7)}, (a, per)
    pt = collections.Counter(r["chain"] for r in R if r["arm"] == a + "-t")
    assert sum(pt.values()) == 8 and set(pt) == set(range(1, 7)) and sorted(pt.values()) == [1, 1, 1, 1, 2, 2], (a, pt)
    assert all(os.path.basename(r["nb_src"]) == "%s-c%d.jsonl" % (a, r["chain"]) for r in R if r["arm"] in (a, a + "-t"))
assert all(r["nb_src"] is None and r["chain"] is None for r in R if r["arm"].startswith("none"))
assert all(r["recognition"] for r in R) and len({r["manifest_sha256"] for r in rows}) == 1
assert {r["checkpoint"] for r in R if r["arm"].endswith("-t")} == {"L2-room4"} and {r["cktick"] for r in R if r["arm"].endswith("-t")} == {44}
assert {r["checkpoint"] for r in rows if not r["arm"].endswith("-t")} == {"L2"}
# balance along the interleave: arm counts in each quarter of the 72 main readers (an early stop leaves arms near-balanced)
main = [r["arm"] for r in R if not r["arm"].endswith("-t")]
for q in range(4):
    print("main readers %2d-%2d:" % (q * 18 + 1, q * 18 + 18), dict(sorted(collections.Counter(main[q * 18:q * 18 + 18]).items())))
print("readers per arm:", dict(sorted(arms.items())))
for a in ("reflect", "lmgame"):
    print(a, "readers per chain:", dict(sorted(collections.Counter(r["chain"] for r in R if r["arm"] == a).items())), "| transfer:", dict(sorted(collections.Counter(r["chain"] for r in R if r["arm"] == a + "-t").items())))
print("plan check: ok")
