"""Why sdlpop-memory-1's reflect-vs-none delta CI excludes 0 while its permutation p is 0.115 (post-hoc). Prints markdown.
run from the repo root: python3 reports/sdlpop-memory-1-owed-2026-12-08/tie_check.py"""
import collections, math, os, sys
from fractions import Fraction as F

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import frozen

sa = frozen.load()
rows = sa.jl(frozen.LEDGER)
assert len(rows) == 120
# reader rates in ledger order with analyse()'s filters (the seeded shuffles depend on the order), as exact fractions and floats
exact = {}
for arm in ("none", "reflect", "lmgame"):
    ms = [sa.run_metrics(r) for r in rows if r["arm"] == arm and r["role"] == "reader" and sa.ok_row(r)]
    exact[arm] = [F(m["deaths"], m["acts"]) for m in ms if m["acts"]]
    assert len(exact[arm]) == 24
val = {k: [float(x) for x in v] for k, v in exact.items()}
a, b, c = val["reflect"], val["none"], val["lmgame"]
shifted_p = lambda x, y, d, reps=sa.CI_REPS, seed=sa.SEED: sa.perm_p([v - d for v in x], y, reps, seed)   # as shift_ci does
k576 = lambda delta: "%+d/576 = %+.5f" % (round(delta * 576), delta)

R, L = sa.compare(a, b), sa.compare(a, c)
assert ("%.4f" % R["p"], "%+.2f" % R["delta"], "%+.2f %+.2f" % tuple(R["delta_ci"])) == ("0.1153", "-0.26", "-0.51 -0.15"), R
assert ("%.4f" % L["p"], "%+.2f %+.2f" % tuple(L["delta_ci"]), L["clear_null"]) == ("0.3830", "-0.40 +0.00", True), L

lo, hi = R["shift_ci"]
groups = collections.Counter(exact["none"])
T = sum(n * n for n in groups.values())
d0, dm, dp, dhi = (sa.delta_at_shift(b, d) for d in (0.0, -1e-12, 1e-12, hi))
p0, pm, pp = (shifted_p(a, b, d) for d in (0.0, -1e-9, 1e-9))
assert d0 == 0 and abs(dm + T / 576) < 1e-12 and abs(dhi - R["delta_ci"][1]) < 1e-12
assert hi < 0 and p0 >= 0.05 and pm >= 0.05 and pp < 0.05, "the explanation below no longer holds"


def exact_p(x, y):
    """the same two-sided rank-sum test with every possible split counted (no random shuffles), by dynamic programming"""
    r = [int(2 * v) for v in sa.midranks(list(x) + list(y))]
    ways = [collections.Counter() for _ in range(len(x) + 1)]; ways[0][0] = 1
    for v in r:
        for k in range(len(x), 0, -1):
            for t, n in list(ways[k - 1].items()): ways[k][t + v] += n
    E = len(x) * (len(r) + 1); obs = abs(sum(r[:len(x)]) - E)
    return sum(n for t, n in ways[len(x)].items() if abs(t - E) >= obs) / math.comb(len(r), len(x))


tiny = F(1, 10**12)
slid = lambda x, d: [v - d for v in exact[x]]


def lower_edge(other, found):
    """The p-value only changes where a slide equals (a reflect rate - an other-arm rate): walk from the search's answer to the exact edge."""
    vals = [float(v) for v in exact["reflect"] + exact[other]]
    res = (max(vals) - min(vals)) * 1.1 / 4096   # resolution of the frozen 12-step bisection
    cuts = sorted({x - y for x in exact["reflect"] for y in exact[other]})
    i = max(j for j, d in enumerate(cuts) if d < found)
    while sa.perm_p(slid("reflect", (cuts[i - 1] + cuts[i]) / 2), exact[other], sa.CI_REPS, sa.SEED) >= 0.05: i -= 1
    edge = cuts[i]
    assert abs(float(edge) - found) <= res
    pv = {n: exact_p(slid("reflect", edge + e), exact[other]) for n, e in (("outside", -tiny), ("at", 0), ("inside", tiny))}
    assert pv["outside"] < 0.05 <= pv["inside"]
    dl = lambda d: sa.delta_at_shift(exact[other], d)
    true_delta = dl(edge) if pv["at"] >= 0.05 else dl(edge + tiny)
    return {"edge": edge, "res": res, "p": pv, "mc": sa.perm_p(slid("reflect", edge), exact[other]),
            "below": dl(edge - tiny), "at": dl(edge), "above": dl(edge + tiny), "true": true_delta}


assert abs(exact_p(a, b) - R["p"]) < 0.005 and abs(exact_p(a, c) - L["p"]) < 0.005
llo, lhi = L["shift_ci"]
EN, EL = lower_edge("none", lo), lower_edge("lmgame", llo)
reported = L["delta_ci"][0]
hl = sorted(x - y for x in a for y in c)[288]
seeds = {round(sa.compare(a, c, reps=1, seed=s)["delta_ci"][0] * 576) for s in range(1, 21)}   # reps=1: only the interval is wanted
assert seeds == {-228}, seeds
flips = EL["true"] <= -0.4
assert flips and EL["p"]["at"] >= 0.05, "the paragraph below says the clear-null call flips"

zeros = {k: sum(x == 0 for x in v) for k, v in exact.items()}
o = ["# Why can the effect-size interval exclude 0 when the test says p = 0.115? (post-hoc check)", "",
     "Delta (Cliff's delta) runs from -1 to +1; 0 means neither arm tends to die more. Both numbers below were recomputed with the "
     "frozen code and match the sealed report: reflect vs none p = %.4f, delta %+.2f, interval %+.2f to %+.2f." %
     (R["p"], R["delta"], *R["delta_ci"]), "",
     "## In plain words", "",
     "The interval is built in two steps: find how far the death rates can be slid before the test rejects the slide, then convert "
     "the two end slides into delta. A slide of exactly 0 is accepted (that is the p = 0.115) and any slide above 0 is rejected, so "
     "the top of the range is exactly 0. The search only gets close, and stopped at %.2g. That hair matters because %d of the 24 "
     "no-notes readers are tied at zero deaths (plus a few other ties): sliding them by any amount, however small, breaks all the "
     "ties at once, and delta jumps from 0 to %+.2f. So the upper end of %+.2f is an artifact; the interval should read **%+.2f to "
     "0.00**, which includes 0 and agrees with the test. **A smaller version of this affects the reflect vs lmgame \"clear null\":** the "
     "search stopped just short of the real lower edge, and at the real edge delta is %+.3f, below the -0.4 line, not %+.3f above "
     "it. The frozen procedure itself says \"yes\" every time (also with 20 other random seeds), because its search never lands exactly "
     "on the edge; but treat the call as **fragile**: it turns on that one point, where p is a borderline %.4f." %
     (hi, zeros["none"], dm, R["delta_ci"][1], EN["true"], EL["true"], reported, EL["p"]["at"]), "",
     "## Reflect vs none: the numbers", "",
     "- Slide (shift) interval, full precision: `%r` to `%r`." % (lo, hi),
     "- Delta for a slide of 0: %s. For -1e-12: %s. For +1e-12: %s. For the interval's top: %s." % (k576(d0), k576(dm), k576(dp), k576(dhi)),
     "- The jump of %d/576 is the sum of squared tie-group sizes in the no-notes arm (%d of it from the zeros: %d x %d)." %
     (T, groups[0] ** 2, groups[0], groups[0]),
     "- Test p-value (%d shuffles, as the interval search uses) at slide 0: %.4f; at -1e-9: %.4f; at +1e-9: %.4f. Below 0.05 means rejected." % (sa.CI_REPS, p0, pm, pp),
     "- Lower end, same check: exact edge %s (p there %.4f with every split counted, so %s), delta %s against %s reported." %
     (EN["edge"], EN["p"]["at"], "accepted" if EN["p"]["at"] >= 0.05 else "rejected", k576(EN["true"]), k576(R["delta_ci"][0])),
     "- Readers with zero deaths: none %d, reflect %d, lmgame %d (of 24 each)." % (zeros["none"], zeros["reflect"], zeros["lmgame"]), "",
     "## Reflect vs lmgame: is the \"clear null\" call solid?", "",
     "The sealed report calls it a clear null because the lower end of the interval is above -0.4 (that is, -230.4/576).", "",
     "- Shift interval, full precision: `%r` to `%r`. The top is exactly 0 because the search starts there (at %r), so the upper end has no jump." % (llo, lhi, hl),
     "- Reported lower end of delta: %s. It clears the line by %.5f." % (k576(reported), reported + 0.4),
     "- Exact edge of the accepted slides: %s = %.10f. The search stopped at %.10f, just inside it (its step size is %.2g)." % (EL["edge"], float(EL["edge"]), llo, EL["res"]),
     "- Delta just outside the edge: %s; exactly at it: %s; just inside it: %s." % (k576(EL["below"]), k576(EL["at"]), k576(EL["above"])),
     "- Is the edge itself accepted? p with every possible split counted: **%.4f** at the edge (accepted, barely); %.4f just outside; "
     "%.4f just inside. With %d random shuffles at the edge: %.4f." % (EL["p"]["at"], EL["p"]["outside"], EL["p"]["inside"], sa.REPS, EL["mc"]),
     "- The frozen search with 20 other random seeds (exploratory) gave -228/576 every time.",
     "- This is a step of %d/576 at a tie point, far smaller than the %d/576 jump above, but the margin to the -0.4 line is only %.1f/576." %
     (round((EL["above"] - EL["at"]) * 576), T, (reported + 0.4) * 576),
     "- So the edge belongs to the interval, its delta is %+.3f, and the frozen rule \"lower bound above -0.4\" is not met there. "
     "The sealed report stands as what the frozen code printed; this is a post-hoc finding about that code." % EL["true"],
     ]
print("\n".join(o))
