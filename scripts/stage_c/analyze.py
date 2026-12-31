#!/usr/bin/env python3
"""Stage C analysis (stdlib only): per-arm median/IQR, exact two-sided Mann-Whitney (all 10-choose-5 style relabelings),
Cliff's delta with a bootstrap 95% CI (seeded). Censored values (None) rank as +infinity (ties among themselves).
usage: analyze.py <cycles.json> [metric ...]    cycles.json: list of {"arm":..., <metrics>}"""
import json, sys, itertools, random, statistics
INF = float("inf")

ZERO_IF_NONE = {"progress_x", "pipes_cleared", "notes_cmds"}  # a missing value is 0 for these
CENSORED = {"attempts_to_target", "decisions_to_target", "ticks_to_target", "attempts_to_ledge", "attempts_to_cave", "ledge_tick", "first_cave_tick"}
# time/attempts-to-event: None = never happened = censored (+inf). Any other None (no jumps -> no hold share, no agent log) is unknown: dropped.
def valid(r): return r.get("status", "ok") == "ok"  # no status = a pre-guard row; INVALID_*: a non-player model ran, replay or ingest failed; unknown_model: player unproven
def vals(rows, arm, m):
    out = []
    for r in rows:
        if r["arm"] != arm or not valid(r): continue
        v = r.get(m)
        if v is not None: out.append(float(v))
        elif m in ZERO_IF_NONE: out.append(0.0)
        elif m in CENSORED: out.append(INF)
    return out

def quant(xs, q):
    s = sorted(xs); k = (len(s) - 1) * q; lo = int(k); hi = min(lo + 1, len(s) - 1)
    a, b = s[lo], s[hi]
    return a if (a == b or k == lo) else a + (b - a) * (k - lo)

def fmt(x): return ">max" if x == INF else (str(int(x)) if x == int(x) else f"{x:.2f}")

def summary(xs):
    if not xs: return "n=0"
    cens = sum(1 for x in xs if x == INF)
    return f"n={len(xs)}, median {fmt(quant(xs,.5))}, IQR {fmt(quant(xs,.25))}-{fmt(quant(xs,.75))}" + (f", {cens} censored" if cens else "")

def U(a, b):  # count of (x in a, y in b) with x>y, ties 0.5
    return sum((x > y) + 0.5 * (x == y) for x in a for y in b)

def mwu_exact(a, b):
    n, m = len(a), len(b); allv = a + b; obs = abs(U(a, b) - n * m / 2); cnt = tot = 0
    for idx in itertools.combinations(range(n + m), n):
        s = set(idx); x = [allv[i] for i in idx]; y = [allv[i] for i in range(n + m) if i not in s]
        tot += 1; cnt += abs(U(x, y) - n * m / 2) >= obs - 1e-9
    return cnt / tot

def cliff(a, b): return (2 * U(a, b) / (len(a) * len(b))) - 1   # P(a>b) - P(a<b)

def boot_ci(a, b, reps=5000, seed=1):
    rnd = random.Random(seed); ds = sorted(cliff([rnd.choice(a) for _ in a], [rnd.choice(b) for _ in b]) for _ in range(reps))
    return ds[int(.025 * reps)], ds[int(.975 * reps) - 1]

def compare(rows, m, a, b):
    x, y = vals(rows, a, m), vals(rows, b, m)
    if len(x) < 2 or len(y) < 2: return f"{m}: {a} vs {b}: too few"
    lo, hi = boot_ci(x, y)
    return f"{m}: {a} vs {b}: delta {cliff(x,y):+.2f} (95% boot CI {lo:+.2f}..{hi:+.2f}), exact MWU p={mwu_exact(x,y):.3f}"

ORDER = ["N", "T", "W", "N2", "XN1", "XN2"]   # XN2 (cycle 2 of the chain, reads cycle 1's notes) is the measured XN cycle; XN1 is reported
PAIRS = [("N", "T"), ("T", "W"), ("N", "W"), ("N", "N2"), ("N2", "T"), ("N", "XN2"), ("XN1", "XN2")]
DEFAULT = {"nx": ["attempts_to_ledge", "max_hold", "share_hold_le10", "share_hold_ge16", "decisions", "tokens_per_observation", "cost"],
           "mari0": ["attempts_to_target", "decisions_to_target", "progress_x", "pipes_cleared", "max_hold", "share_hold_le3", "share_hold_ge20",
                     "n_jumps", "decisions", "notes_cmds", "tokens_per_observation", "cost"]}

def md(rows, ms):
    arms = [a for a in ORDER if any(r["arm"] == a for r in rows)] + sorted({r["arm"] for r in rows} - set(ORDER))
    out = ["| arm | n | reached target | " + " | ".join(ms) + " |", "|---|---|---|" + "---|" * len(ms)]
    for a in arms:
        rs = [r for r in rows if r["arm"] == a and valid(r)]
        reach = sum(1 for r in rs if r.get("target_reached", r.get("ledge_reached")))
        out.append(f"| {a} | {len(rs)} | {reach}/{len(rs)} | " + " | ".join(summary(vals(rows, a, m)).split(", ", 1)[-1] if vals(rows, a, m) else "-" for m in ms) + " |")
    out += ["", "Pairwise (Cliff's delta = P(first>second) - P(first<second); exact two-sided MWU):", "", "| metric | pair | delta (95% boot CI) | MWU p |", "|---|---|---|---|"]
    for m in ms:
        for a, b in PAIRS:
            x, y = vals(rows, a, m), vals(rows, b, m)
            if len(x) < 2 or len(y) < 2: continue
            lo, hi = boot_ci(x, y)
            out.append(f"| {m} | {a} vs {b} | {cliff(x, y):+.2f} ({lo:+.2f}..{hi:+.2f}) | {mwu_exact(x, y):.3f} |")
    return "\n".join(out)

if __name__ == "__main__":
    args = sys.argv[1:]; game = "nx"; fmt_md = "--md" in args
    if "--game" in args: i = args.index("--game"); game = args[i + 1]; del args[i:i + 2]
    args = [a for a in args if a != "--md"]
    rows = json.load(open(args[0])); assert rows, "no cycles"
    dropped = [r for r in rows if not valid(r)]
    if dropped: print(f"dropped {len(dropped)} of {len(rows)} rows (status not ok): " + ", ".join(f'{r.get("arm")}:{r.get("status")}' for r in dropped), file=sys.stderr)
    rows = [r for r in rows if valid(r)]; assert rows, "no valid cycles"
    ms = args[1:] or DEFAULT[game]
    if fmt_md: print(md(rows, ms)); sys.exit(0)
    arms = [a for a in ORDER if any(r["arm"] == a for r in rows)]
    for m in ms:
        print(f"\n{m}")
        for a in arms: print(f"  {a}: {summary(vals(rows, a, m))}")
        for a, b in PAIRS:
            if a in arms and b in arms: print("  " + compare(rows, m, a, b))
