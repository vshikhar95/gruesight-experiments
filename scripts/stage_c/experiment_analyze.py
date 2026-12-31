#!/usr/bin/env python3
"""Analysis entry point of an experiment (design D4, C6, gates G4). Stdlib only.
usage: experiment_analyze.py MANIFEST [--json]      the report of a sealed, verified experiment
       experiment_analyze.py --test                 self-check of the statistics
`analyse(exp)` takes ONE sealed snapshot (`exp_ledger.sealed_state`, the sealed snapshot with its events and experiment row: it refuses an unsealed experiment and a record whose sha is not the seal's),
runs `verify` on those rows and that sha, refuses anything but a `complete` verdict and an `exploratory = true` manifest, and computes from the
ledger rows only: it opens no run, no run file, no other database read. The report header cites `records_sha256`. Arm ids come from the manifest;
exclusions come only from `exp_verify.excluded`.
The pre-registered statistics of an experiment are that experiment's own plan: a plan-specific analysis is a function of the same `rows`
(the statistics below work on plain lists of numbers). The first SDLPoP memory experiment's analysis is frozen at commit e5ca699."""
import json, math, os, random, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import analyze, exp_ledger, exp_runstore, exp_verify
from exp_db import ExperimentError

ALPHA, SESOI, REPS, CI_REPS, SEED = 0.05, -0.4, 100_000, 4_000, 20261128


# ---------- statistics ----------
def midranks(v):
    o = sorted(range(len(v)), key=v.__getitem__); r = [0.0] * len(v); i = 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]: j += 1
        for k in range(i, j + 1): r[o[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def perm_p(a, b, reps=REPS, seed=SEED):
    """two-sided Monte-Carlo permutation p of the rank-sum (Mann-Whitney) statistic over pooled midranks; ties handled by midranks; (hits+1)/(reps+1)."""
    n, N = len(a), len(a) + len(b); r = midranks(list(a) + list(b)); E = n * (N + 1) / 2
    obs = abs(sum(r[:n]) - E) - 1e-9; rng = random.Random(seed); idx = range(N); get = r.__getitem__
    return (1 + sum(abs(sum(map(get, rng.sample(idx, n))) - E) >= obs for _ in range(reps))) / (reps + 1)


def holm(ps):
    o = sorted(range(len(ps)), key=ps.__getitem__); adj = [0.0] * len(ps); run = 0.0
    for k, i in enumerate(o): run = max(run, min(1.0, (len(ps) - k) * ps[i])); adj[i] = run
    return adj


def shift_ci(a, b, reps=CI_REPS, seed=SEED, alpha=ALPHA, steps=12):
    """95% CI for the location shift of a vs b by permutation inversion: the set of shifts d for which the permutation test of (a - d) vs b
    does not reject. The two boundaries are found by bisection (the p-value is monotone in d on common random numbers). Returns (lo, hi), +-inf
    when no boundary exists within 1.1 x the pooled range. Not a bootstrap."""
    allv = list(a) + list(b); lim = (max(allv) - min(allv)) * 1.1 or 1.0
    diffs = sorted(x - y for x in a for y in b); hl = diffs[len(diffs) // 2]   # Hodges-Lehmann centre
    rej = lambda d: perm_p([x - d for x in a], b, reps, seed) < alpha
    if rej(hl): return hl, hl
    def edge(sign):
        far = hl + sign * lim
        if not rej(far): return sign * math.inf
        ok, bad = hl, far
        for _ in range(steps):
            m = (ok + bad) / 2
            if rej(m): bad = m
            else: ok = m
        return ok
    return edge(-1), edge(1)


def delta_at_shift(b, d):
    """population Cliff's delta of a pure location shift d of the control distribution (empirical b): cliff(b + d, b). Monotone in d."""
    return analyze.cliff([x + d for x in b], b)


def compare(a, b, reps=REPS, ci_reps=CI_REPS, seed=SEED, ci=True):
    if len(a) < 2 or len(b) < 2: return {"na": len(a), "nb": len(b), "note": "too few"}
    out = {"na": len(a), "nb": len(b), "p": perm_p(a, b, reps, seed), "delta": analyze.cliff(a, b),
           "med_a": analyze.quant(a, .5), "med_b": analyze.quant(b, .5)}
    if ci:
        lo, hi = shift_ci(a, b, ci_reps, seed)
        f = lambda d: -1.0 if d == -math.inf else 1.0 if d == math.inf else delta_at_shift(b, d)
        out.update(shift_ci=[lo, hi], delta_ci=[f(lo), f(hi)], clear_null=f(lo) > SESOI)
    return out


def km_median(times, events):
    """Kaplan-Meier median (smallest t with S(t) <= .5), None if never reached."""
    s, n = 1.0, len(times)
    for t in sorted({t for t, e in zip(times, events) if e}):
        d = sum(1 for x, e in zip(times, events) if x == t and e); s *= 1 - d / sum(1 for x in times if x >= t)
        if s <= 0.5: return t
    return None


def logrank_z2(times, events, grp):
    num = var = 0.0
    for t in sorted({t for t, e in zip(times, events) if e}):
        n = sum(1 for x in times if x >= t); n1 = sum(1 for x, g in zip(times, grp) if x >= t and g)
        d = sum(1 for x, e in zip(times, events) if x == t and e); d1 = sum(1 for x, e, g in zip(times, events, grp) if x == t and e and g)
        num += d1 - d * n1 / n
        if n > 1: var += d * (n1 / n) * (1 - n1 / n) * (n - d) / (n - 1)
    return num * num / var if var else 0.0


def logrank_perm(ta, ea, tb, eb, reps=5000, seed=SEED):
    t, e = list(ta) + list(tb), list(ea) + list(eb); g = [1] * len(ta) + [0] * len(tb); obs = logrank_z2(t, e, g) - 1e-9
    rng = random.Random(seed); return (1 + sum(logrank_z2(t, e, rng.sample(g, len(g))) >= obs for _ in range(reps))) / (reps + 1)


def f3(x): return "-" if x is None else ("%.3f" % x if isinstance(x, float) else str(x))


def cmp_md(k, c):
    if "p" not in c: return ["- %s: too few (%s v %s)" % (k, c["na"], c["nb"])]
    o = ["- **%s**: n %d v %d, median %.3f v %.3f, perm p %.4f%s, Cliff delta %+.2f" % (k, c["na"], c["nb"], c["med_a"], c["med_b"], c["p"],
         " (Holm %.4f)" % c["p_holm"] if "p_holm" in c else "", c["delta"])]
    if "delta_ci" in c: o.append("  - delta 95%% CI (shift-test inversion) %+.2f..%+.2f; shift CI %s; clear null (lower bound > -0.4): %s" %
                                 (c["delta_ci"][0], c["delta_ci"][1], "..".join("%+.3f" % v for v in c["shift_ci"]), "YES" if c["clear_null"] else "no"))
    if "chains" in c:
        o.append("  - per chain (delta vs comparison arm): " + ", ".join("c%s %+.2f (n=%d)" % (ch, v["delta"], v["n"]) for ch, v in c["chains"].items())
                 + "; delta<0 in %d, need %d" % (c["chains_negative"], c["chains_needed"]))
        o.append("  - positive rule: **%s**" % ("MET" if c["positive"] else "not met"))
    return o


# ---------- the analysis ----------
def table(exp, rows):
    """Per arm, role and (where the arm has chains, or reads another arm's chains) chain: the kept ledger rows' totals, from ledger fields only."""
    m = exp.m
    chained = {a["id"] for a in m["arm"] if a.get("chains") or a.get("notebooks_from")}
    groups = {}
    replaced = exp_verify.replaced_idx(exp, rows)   # a row a valid replacement stands in for is not analysed with its replacement
    for r in rows:
        if exp_verify.excluded(r, m, replaced):
            continue
        key = (r["arm"], r["role"], r.get("chain") if r["arm"] in chained else None)
        g = groups.setdefault(key, {"runs": 0, "steps": 0, "ticks": 0, "deaths": 0, "episodes": 0})
        g["runs"] += 1
        g["steps"] += r.get("steps") or 0
        g["ticks"] += r.get("ticks") or 0
        g["deaths"] += r.get("deaths") or 0
        g["episodes"] += len(r.get("episodes") or [])
    order = {a["id"]: i for i, a in enumerate(m["arm"])}
    out = []
    for (arm, role, chain), g in sorted(groups.items(), key=lambda kv: (order.get(kv[0][0], 99), kv[0][1], kv[0][2] is None, kv[0][2] or 0)):
        out.append({"arm": arm, "role": role, "chain": chain, **g,
                    "deaths_per_1000_steps": 1000 * g["deaths"] / g["steps"] if g["steps"] else None,
                    "deaths_per_1000_ticks": 1000 * g["deaths"] / g["ticks"] if g["ticks"] else None})
    return out


def analyse(exp, bin=None, timeout=60):
    """The report object of a sealed experiment. Refuses: an exploratory manifest, an unsealed experiment, a changed record, a verdict other than `complete`."""
    if exp.m.get("exploratory"):
        raise ExperimentError("experiment %s is exploratory: its numbers never become a result" % exp.id)
    if exp.m.get("plumbing"):
        raise ExperimentError("experiment %s is a plumbing run on the mock game: its numbers never become a result" % exp.id)
    rows, sha, events, exp_row = state = exp_ledger.sealed_state(exp)   # the one read: the rows and the sha every number below comes from
    v = exp_verify.verify(exp, state, bin or exp_runstore.resolve_bin(exp), timeout)
    if not v.complete:
        raise ExperimentError("experiment %s: verify says %s, not complete: %s" % (exp.id, v.verdict, "; ".join(
            "%s%s: %s" % (f.check, "" if f.idx is None else " idx %s" % f.idx, f.message) for f in v.blocking) or "rows missing %s" % v.missing))
    return {"experiment": exp.id, "records_sha256": sha, "manifest_sha256": exp.manifest_sha256, "verdict": v.verdict,
            "arms": [a["id"] for a in exp.m["arm"]], "ledger_rows": len(rows), "counts": v.counts, "spend_usd": v.spend,
            "flags": [{"check": f.check, "idx": f.idx, "message": f.message} for f in v.findings],
            "table": table(exp, rows)}


def md(R):
    o = ["# Analysis of %s" % R["experiment"], "",
         "- records_sha256: %s" % R["records_sha256"], "- manifest_sha256: %s" % R["manifest_sha256"],
         "- verify: %s, %d ledger rows, spend %.4f usd" % (R["verdict"], R["ledger_rows"], R["spend_usd"]), "", "## Runs per arm and role (planned, kept, excluded by rule)", ""]
    for arm, roles in R["counts"].items():
        for role, c in roles.items():
            o.append("- %s %s: planned %d, present %d, kept %d, excluded %s" % (arm, role, c["planned"], c["present"], c["kept"], c["excluded"] or "none"))
    o += ["", "## Kept rows: descriptive totals", "", "| arm | role | chain | runs | steps | ticks | deaths | deaths/1000 steps | deaths/1000 ticks | episodes |", "|" + "---|" * 10]
    for t in R["table"]:
        o.append("| %s | %s | %s | %d | %d | %d | %d | %s | %s | %d |" % (t["arm"], t["role"], f3(t["chain"]), t["runs"], t["steps"], t["ticks"], t["deaths"],
                                                                  f3(t["deaths_per_1000_steps"]), f3(t["deaths_per_1000_ticks"]), t["episodes"]))
    o += ["", "## Flags (not blocking)", ""] + ["- %s%s: %s" % (f["check"], "" if f["idx"] is None else " idx %s" % f["idx"], f["message"]) for f in R["flags"]] if R["flags"] else []
    return "\n".join(o)


# ---------- self-test ----------
def test():
    # permutation p against the exact enumeration, with and without ties
    assert abs(perm_p([1, 2, 3], [4, 5, 6], 20000, 1) - 0.1) < 0.01
    for a, b in (([0, 0, 1, 2], [0, 1, 3, 5]), ([0, 0, 0, 1, 2, 2], [0, 1, 1, 3, 3, 5])):
        assert abs(perm_p(a, b, 40000, 1) - analyze.mwu_exact(a, b)) < 0.01, (a, b)
    assert midranks([1, 1, 3]) == [1.5, 1.5, 3] and abs(perm_p([5, 5, 5], [5, 5, 5], 500, 1) - 1) < 1e-9
    # Holm
    h = holm([0.01, 0.04]); assert abs(h[0] - 0.02) < 1e-12 and abs(h[1] - 0.04) < 1e-12
    h = holm([0.04, 0.03]); assert abs(h[0] - 0.06) < 1e-12 and abs(h[1] - 0.06) < 1e-12
    # CI direction: a clearly lower than b => delta < 0, shift CI below 0 and ordered, delta CI ordered; a null sample brackets 0
    rng = random.Random(3); b = [rng.gauss(1.0, .3) for _ in range(24)]; a = [rng.gauss(.4, .3) for _ in range(24)]
    c = compare(a, b, 5000, 600, 1); lo, hi = c["shift_ci"]
    assert c["delta"] < -.5 and c["p"] < .01 and lo < hi < 0 and c["delta_ci"][0] <= c["delta_ci"][1] < 0 and not c["clear_null"], c
    a0 = [rng.gauss(1.0, .3) for _ in range(24)]; c0 = compare(a0, b, 5000, 600, 1)
    assert c0["shift_ci"][0] < 0 < c0["shift_ci"][1] and c0["delta_ci"][0] < 0 < c0["delta_ci"][1], c0
    assert km_median([1, 2, 3, 4], [1, 1, 1, 1]) == 2 and km_median([5, 5], [0, 0]) is None
    print("self-test ok")


if __name__ == "__main__":
    if "--test" in sys.argv:
        test()
        sys.exit()
    import experiment
    av = [x for x in sys.argv[1:] if x != "--json"]
    if len(av) != 1:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    try:
        R = analyse(experiment.load(av[0]))
    except ExperimentError as e:
        print("experiment_analyze: %s" % e, file=sys.stderr)
        sys.exit(2)
    print(json.dumps(R, indent=1, sort_keys=True) if "--json" in sys.argv else md(R))
