#!/usr/bin/env python3
"""Sessions with a refused command (not a pre-registered analysis). Reads each run's cycle/claude.json; writes nothing.
usage, from the repo root: python3 reports/sdlpop-memory-1-owed-2026-12-08/refusals.py"""
import collections, json, sys
sys.dont_write_bytecode = True
import frozen

rows = [json.loads(line) for line in open(frozen.LEDGER) if line.strip()]
assert len(rows) == 120, len(rows)
hit = []
for r in rows:
    j = json.load(open(r["run"] + "/cycle/claude.json"))
    res = j if isinstance(j, dict) else [x for x in j if x.get("type") == "result"][-1]
    assert isinstance(res.get("permission_denials"), list), "no permission_denials field: session %s" % r["idx"]
    if res["permission_denials"]:
        hit.append((r, res))
print("%d of %d sessions had at least one refused command; ledger status of those: %s\n" % (len(hit), len(rows), sorted({r["status"] for r, _ in hit})))
for (arm, role), n in sorted(collections.Counter((r["arm"], r["role"]) for r, _ in hit).items()):
    print("- %s %s: %d" % (arm, role, n))
print("\nClosing message of the five sessions that appear to have stopped for this reason:")
for r, res in hit:
    if r["idx"] in (1, 12, 16, 31, 115):
        print("\n### session %d (%s %s, %d acts)\n%s" % (r["idx"], r["arm"], r["role"], r["acts"], (res.get("result") or "").strip()[-600:]))
