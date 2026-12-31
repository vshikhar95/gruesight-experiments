#!/usr/bin/env python3
"""Error rates of the frozen sdlpop-memory-1 analysis, by simulation (study-gates section 12 Q3).
usage, from the repo root: python3 reports/sdlpop-memory-1-owed-2026-12-08/weak_null.py [sims-per-world, default 1000]
Writes weak_null.md and weak_null.json beside this file. The statistics are the frozen module's (frozen.py); the world model is
scripts/stage_c/exp_rehearsal.py's. Stdlib only, fixed seed, no model calls, reads the real study data and writes none of it."""
import bisect, collections, json, math, multiprocessing, os, sys, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.append(os.path.join(ROOT, "scripts", "stage_c"))
from exp_rehearsal import _poisson, _rng, chain_effects, chain_key, FPR_BAND, CLEAR_NULL_MAX, HOLM_MAX
import frozen

S = frozen.load()
assert not S.analyze.__file__.startswith(ROOT + os.sep), "cliff must come from the frozen commit, not the current tree"
ARMS = (S.NONE, S.OURS, S.LMG)
SIMS, P_REPS, SEED, PESSIMISTIC_SD = 1000, 2000, 20261208, 1.0
CHAINS, NEED = 6, 5          # analyse(): need = chains - 1 when chains > 3
AT_ZERO = 3e-4               # a shift this small is "zero": nonzero rate differences are >= 1/(50*50), bisection error is below this


def jl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


PLAN = [p for p in jl(os.path.join(ROOT, "reports", "sdlpop-memory-1", "plan.jsonl")) if p["arm"] in ARMS]
READERS = [p for p in PLAN if p["role"] == "reader"]
REAL = []   # (arm, chain, deaths, acts) per real reader
for r in jl(frozen.LEDGER):
    if r["arm"] in ARMS and r["role"] == "reader" and S.ok_row(r):
        m = S.run_metrics(r)
        REAL.append((r["arm"], r.get("chain"), m["deaths"], m["acts"]))
assert len(READERS) == len(REAL) == 72, "expected 72 readers, plan %d ledger %d" % (len(READERS), len(REAL))
TOTAL = {a: (sum(x[2] for x in REAL if x[0] == a), sum(x[3] for x in REAL if x[0] == a)) for a in ARMS}
assert TOTAL == {"none": (24, 815), "reflect": (14, 913), "lmgame": (19, 724)}, "ledger differs from analysis.md: %r" % TOTAL
NONE_ACTS = [x[3] for x in REAL if x[0] == S.NONE]
BASE = TOTAL[S.NONE][0] / TOTAL[S.NONE][1]


# ---------- the frozen decision rule ----------
def decide(readers, reps):
    """readers: (arm, chain, rate). The primary and positive rule as the frozen analyse() applies them, from the frozen functions."""
    v = {a: [x for arm, _, x in readers if arm == a] for a in ARMS}
    rn = S.compare(v[S.OURS], v[S.NONE], reps, S.CI_REPS, S.SEED)
    rl = S.compare(v[S.OURS], v[S.LMG], reps, S.CI_REPS, S.SEED, ci=False)
    for c, adj, other in zip((rn, rl), S.holm([rn["p"], rl["p"]]), (S.NONE, S.LMG)):
        chains = collections.defaultdict(list)
        for arm, ch, x in readers:
            if arm == S.OURS:
                chains[ch].append(x)
        assert len(chains) == CHAINS
        c["p_holm"] = adj
        c["neg"] = sum(S.analyze.cliff(xs, v[other]) < 0 for xs in chains.values())
        c["positive"] = adj < S.ALPHA and c["delta"] < 0 and c["neg"] >= NEED
    return rn, rl


# ---------- the world model ----------
def reader_rate(rng, multiplier):
    acts = rng.choice(NONE_ACTS)
    return _poisson(rng, BASE * acts * multiplier) / acts


def simulate(job):
    """One simulated study of one world, run through the frozen rule."""
    w, k = job
    u = chain_effects(PLAN, w["chain_sd"], _rng(SEED, w["name"], k, "chains"))
    readers = []
    for p in READERS:
        ratio = {S.OURS: w["ratio"], S.LMG: w["lmgame_ratio"]}.get(p["arm"], 1.0)
        readers.append((p["arm"], p["chain"], reader_rate(_rng(SEED, w["name"], k, p["idx"]), ratio * math.exp(u.get(chain_key(p), 0.0)))))
    rn, rl = decide(readers, P_REPS)
    lo, hi = rn["delta_ci"]
    excl = (lo > 0 or hi < 0) and rn["p"] >= S.ALPHA
    t = w["true_delta"]
    return {"raw_sig": rn["p"] < S.ALPHA, "holm_sig": rn["p_holm"] < S.ALPHA, "family_sig": min(rn["p_holm"], rl["p_holm"]) < S.ALPHA,
            "positive": rn["positive"], "positive_vs_lmgame": rl["positive"], "clear_null": rn["clear_null"], "ci_excl0_p_ns": excl,
            "ci_excl0_p_ns_end_at_zero": excl and min(map(abs, rn["shift_ci"])) < AT_ZERO,
            "ci_covers": lo <= t <= hi, "ci_misses_low": hi < t, "ci_misses_high": lo > t}


# ---------- the true delta of a world ----------
def rate_dist(chain_sd, ratio):
    """Distribution of one reader's death rate in a world (a fresh chain draw per reader): {rate: probability}. Exact up to the
    numerical integral over the chain draw, so it stands in for an infinitely large simulation."""
    zs = [i / 8 for i in range(-40, 41)] if chain_sd else [0.0]
    total = sum(math.exp(-z * z / 2) for z in zs)
    out = collections.defaultdict(float)
    for acts in NONE_ACTS:
        for z in zs:
            mu = BASE * acts * ratio * math.exp(chain_sd * z)
            weight = math.exp(-z * z / 2) / total / len(NONE_ACTS)
            p, cum, k = math.exp(-mu), 0.0, 0
            while cum < 1 - 1e-10 and (k <= mu or p > 1e-14):
                out[k / acts] += weight * p
                cum += p
                k += 1
                p *= mu / k
    return out


def true_delta(chain_sd, ratio, other_sd=0.0, other_ratio=1.0):
    """Cliff's delta of a (chain_sd, ratio) reader against another arm's reader; the default other arm is `none`."""
    a, b = rate_dist(chain_sd, ratio), rate_dist(other_sd, other_ratio)
    keys = sorted(b)
    cum = [0.0]
    for x in keys:
        cum.append(cum[-1] + b[x])
    return sum(p * (cum[bisect.bisect_left(keys, x)] - (cum[-1] - cum[bisect.bisect_right(keys, x)])) for x, p in a.items())


def ratio_for(chain_sd, target):
    lo, hi = 0.001, 5.0
    assert true_delta(chain_sd, lo) < target < true_delta(chain_sd, hi), "target delta unreachable"
    for _ in range(30):
        m = math.sqrt(lo * hi)
        lo, hi = (m, hi) if true_delta(chain_sd, m) < target else (lo, m)
    return math.sqrt(lo * hi)


def chain_sd_estimate():
    """Post hoc moment estimate: how much more do the 6 chain death counts of a notebook arm scatter than chance (Poisson) allows?"""
    per_arm, x2_all, den_all, df_all = {}, 0.0, 0.0, 0
    for a in (S.OURS, S.LMG):
        deaths, acts = TOTAL[a]
        x2, sq = 0.0, 0.0
        for c in range(1, CHAINS + 1):
            d = sum(x[2] for x in REAL if x[:2] == (a, c))
            e = deaths * sum(x[3] for x in REAL if x[:2] == (a, c)) / acts
            x2 += (d - e) ** 2 / e
            sq += e * e
        den = deaths - sq / deaths
        per_arm[a] = {"chi_square": x2, "df": CHAINS - 1, "sd": math.sqrt(math.log1p(max(0.0, (x2 - CHAINS + 1) / den)))}
        x2_all, den_all, df_all = x2_all + x2, den_all + den, df_all + CHAINS - 1
    return {"sd": math.sqrt(math.log1p(max(0.0, (x2_all - df_all) / den_all))), "chi_square": x2_all, "df": df_all, "per_arm": per_arm}


def self_check():
    # 1. the glue reproduces the published result on the real readers (analysis.md)
    rn, rl = decide([(a, c, d / n) for a, c, d, n in REAL], S.REPS)
    got = (round(rn["p"], 4), round(rn["p_holm"], 4), round(rn["delta"], 2), [round(x, 2) for x in rn["delta_ci"]], rn["neg"], rn["positive"], rn["clear_null"])
    assert got == (0.1153, 0.2307, -0.26, [-0.51, -0.15], 4, False, False), got
    assert (round(rl["p"], 4), rl["neg"], rl["positive"]) == (0.3830, 4, False), rl
    # 2. no effect and no chain differences is a true delta of 0
    assert abs(true_delta(0, 1)) < 1e-9
    # 3. the true-delta calculation agrees with drawing from the simulator itself
    rng = _rng(SEED, "check")
    a = [reader_rate(rng, 0.4 * math.exp(rng.gauss(0, 0.7))) for _ in range(4000)]
    b = [reader_rate(rng, 1.0) for _ in range(4000)]
    assert abs(S.analyze.cliff(a, b) - true_delta(0.7, 0.4)) < 0.03
    # 4. real shift-0 tie jump behind the odd interval: p is not rejected at 0, is on one side of it only
    va, vb = ([d / n for arm, _, d, n in REAL if arm == x] for x in (S.OURS, S.NONE))
    return {"shift_minus_tiny": S.perm_p([x + 1e-9 for x in va], vb), "shift_zero": S.perm_p(va, vb), "shift_plus_tiny": S.perm_p([x - 1e-9 for x in va], vb),
            "delta_at_minus_tiny": S.delta_at_shift(vb, -1e-9), "real_shift_ci": rn["shift_ci"]}


# ---------- report ----------
LABELS = {("null", "none"): "sharp null",
          ("null", "data estimate"): "weak null, repo model, data estimate", ("null", "pessimistic"): "weak null, repo model, pessimistic",
          ("null_balanced", "data estimate"): "weak null, balanced, data estimate", ("null_balanced", "pessimistic"): "weak null, balanced, pessimistic"}
def pct(r):
    return "%.1f%% ± %.1f" % (100 * r["rate"], 100 * r["se"])


def table(worlds, cols):
    out = ["| world | " + " | ".join(h for h, _ in cols) + " |", "|" + "---|" * (len(cols) + 1)]
    for w in worlds:
        out.append("| %s | " % w["label"] + " | ".join(f(w) for _, f in cols) + " |")
    return out


def col(key):
    return lambda w: pct(w["results"][key])


def report(R):
    W = R["worlds"]
    by = lambda kind: [w for w in W if w["kind"] == kind]
    sharp, repo_est, repo_pess = by("null")
    bal_est, bal_pess = by("null_balanced")
    nulls = [sharp, bal_est, repo_est, bal_pess, repo_pess]
    eff, obs = by("effect_sesoi"), by("effect_observed")
    est, tie = R["chain_sd_estimate"], R["real_tie_jump"]
    rate = lambda w, key: w["results"][key]["rate"]
    P = lambda w, key: "%.0f%%" % (100 * rate(w, key))
    ok_raw = lambda w: FPR_BAND[0] <= rate(w, "raw_sig") <= FPR_BAND[1]
    ok_holm = lambda w: rate(w, "family_sig") <= HOLM_MAX
    verdict = lambda ok: "pass" if ok else "**FAIL**"
    clear_ok = all(rate(w, "clear_null") <= CLEAR_NULL_MAX for w in eff)
    o = ["# sdlpop-memory-1: how often does the frozen analysis get it wrong?", "",
         "Post hoc simulation, run after the result was known (study-gates §12 Q3). The frozen test is unchanged. "
         "%d made-up studies per world, seed %d, no model calls. Regenerate: `python3 reports/sdlpop-memory-1-owed-2026-12-08/weak_null.py`."
         % (R["sims"], R["seed"]), "", "## What was found", "",
         "1. **The test raises false alarms too often when notebooks differ in quality (Q3).** A **false positive** is calling a difference when none exists. "
         "The test aims for 5%% of the time (it calls a difference when **p < 0.05**, where p is roughly how easily luck alone would give a gap this big). "
         "With all 6 notebooks equally good (the **sharp null**) it is %s: fine. With notebooks that differ but help nobody on average (the **weak null**, two versions, see section 1) "
         "it is %s to %s at the difference estimated from our data and %s to %s at a pessimistic one. The allowed range is 3%% to 7%%. "
         "Cause: the test treats every reader as independent, but 4 readers sharing a notebook are alike." % (P(sharp, "raw_sig"), P(bal_est, "raw_sig"), P(repo_est, "raw_sig"), P(bal_pess, "raw_sig"), P(repo_pess, "raw_sig")),
         "2. **Memory-1's verdict stands.** It found no significant effect (p = 0.115). A test that is too eager to find one only makes \"not shown\" firmer, "
         "and the honest p is probably somewhat higher. \"Not shown\" is not \"no effect\".",
         "3. **The \"clear null\" label is wrong too often.** The study says **clear null** when it believes it has ruled out the smallest effect we cared about: "
         "**delta** -0.4, where delta is the chance a `reflect` reader dies more often than a `none` reader minus the chance it dies less often. "
         "When that effect is really there, the label still appears in %s to %s of studies (limit 7%%), even with identical notebooks. "
         "Memory-1 printed \"clear null: YES\" for `reflect` vs `lmgame`, with the lower end right at -0.40; do not lean on it (see also `tie_check.md`). (That comparison's label was not simulated on its own.)"
         % (P(min(eff, key=lambda w: rate(w, "clear_null")), "clear_null"), P(max(eff, key=lambda w: rate(w, "clear_null")), "clear_null")),
         "4. **Power was better than planned for an effect of that size, and poor for the one observed.** **Power** is the chance of detecting a real effect. "
         "The plan said 67%% (59%% after correcting for making two comparisons). Simulated at delta -0.4: about %s and %s. "
         "Do not treat the gain over the plan as firm: it depends on how the effect was modelled (a lower death rate, which leaves more readers at zero), "
         "and the gap from the plan's figure is unexplained. The same applies to finding 3's percentages. "
         "If the notebook's real effect is what memory-1 happened to see (about half the death rate), power is only %s or less."
         % (P(eff[0], "raw_sig"), P(eff[0], "holm_sig"), P(max(obs, key=lambda w: rate(w, "raw_sig")), "raw_sig")),
         "5. **The published uncertainty range is off at one end.** Memory-1 reported delta -0.26 with a **95%% interval** (the range of values the data allow) of "
         "-0.51 to -0.15, which excludes \"no effect\" although p = 0.115 does not. This is a quirk of the frozen code when many readers tie at zero deaths, "
         "not evidence of an effect. It appears in %s of studies where the notebooks are identical and useless." % P(sharp, "ci_excl0_p_ns"), "",
         "## Other words in the tables", "",
         "- **True delta:** delta's real value in a made-up world, where we know it. 0 is no difference; negative favours the notebook.",
         "- **Holm:** the correction for making two comparisons (vs `none`, vs `lmgame`). **Family error:** at least one of the two passes after correction although nothing is going on (limit 6.5%).",
         "- **Positive rule:** corrected p < 0.05, delta below 0, and delta below 0 in at least 5 of the 6 notebooks.",
         "- **Coverage:** how often the 95% interval contains the true delta. It should be about 95%.",
         "- **Chain SD:** how much notebooks differ in quality (spread of the log of the death rate). 0 means all alike; 1 means a typical notebook multiplies or divides the death rate by about 2.7.",
         "- **±:** the **Monte-Carlo standard error**, the noise from running a finite number of made-up studies. The likely range is about twice it either way.", "",
         "## 1. Q3: the notebooks do nothing", "",
         "Two versions of the weak null. **Repo model:** the rehearsal code as it stands; the typical notebook is neutral, but a few bad ones add more deaths than good ones remove, "
         "so the true delta drifts above 0 (`reflect` slightly worse). **Balanced:** the same, with the death rate nudged down until the true delta is exactly 0. "
         "The balanced rows are the clean test of false alarms.", ""]
    o += table(nulls,
               [("chain SD", lambda w: "%.2f" % w["chain_sd"]), ("true delta", lambda w: "%+.3f" % w["true_delta"]), ("raw p<0.05", col("raw_sig")),
                ("in 3-7%?", lambda w: verdict(ok_raw(w))), ("family error", col("family_sig")), ("≤6.5%?", lambda w: verdict(ok_holm(w))),
                ("positive rule", col("positive")), ("says clear null", col("clear_null"))])
    o += ["", "The positive rule only counts differences in the notebook's favour, so with no effect it should fire in at most about 2.5%%. "
          "It stays there at the data estimate (%s) but not at the pessimistic one (%s): the 5-of-6-notebooks condition does not fully protect against differing notebooks."
          % (pct(bal_est["results"]["positive"]), pct(bal_pess["results"]["positive"])),
          "The plan said a true null gives a clear null \"about 2 in 3\" of the time; that holds (%s to %s)."
          % (P(min(nulls, key=lambda w: rate(w, "clear_null")), "clear_null"), P(max(nulls, key=lambda w: rate(w, "clear_null")), "clear_null")),
          "", "## 2. There is a real effect: is it missed or ruled out?", "",
          "The first three rows set the `reflect` death rate so the true delta is -0.4. The last three use the ratio memory-1 happened to observe (%.2f times the `none` rate), "
          "which gives a smaller delta. `lmgame` helps nobody in every row (repo model)." % R["observed_ratio"], ""]
    o += table(eff + obs, [("chain SD", lambda w: "%.2f" % w["chain_sd"]), ("rate ratio", lambda w: "%.2f" % w["ratio"]), ("true delta", lambda w: "%+.3f" % w["true_delta"]),
                           ("says clear null", col("clear_null")), ("raw p<0.05", col("raw_sig")), ("Holm p<0.05", col("holm_sig")), ("positive rule", col("positive"))])
    o += ["", "Wrong \"clear null\" at most 7% when the true delta is -0.4: " + verdict(clear_ok) + ". Power is reported, not gated (§12 Q4).",
          "In the observed-ratio rows the true effect is smaller than 0.4, so \"clear null\" is not strictly wrong there, but it must not be read as \"no effect\".",
          "", "## 3. The 95% interval", ""]
    o += table(nulls + eff + obs, [("true delta", lambda w: "%+.3f" % w["true_delta"]), ("coverage", col("ci_covers")), ("interval wholly below truth", col("ci_misses_low")),
                   ("interval wholly above truth", col("ci_misses_high")), ("excludes 0 but p≥0.05", col("ci_excl0_p_ns"))])
    o += ["", "**Why the range can exclude 0.** Many readers die zero times, so many death rates tie exactly. The interval code asks which sideways shifts of the `reflect` rates the data allow. "
          "On the real data: shifted a hair one way p = %.2f, not shifted p = %.3f, a hair the other way p = %.3f. So \"no shift\" is allowed and sits right at the edge. "
          "The code's search stops a hair short of it, and turning that hair into a delta counts every tie as a win for `reflect`: %.2f instead of 0. "
          "Read correctly, memory-1's upper end would be 0.00, not -0.15. The clear-null verdict uses only the lower end, and for `reflect` vs `none` it does not change."
          % (tie["shift_minus_tiny"], tie["shift_zero"], tie["shift_plus_tiny"], tie["delta_at_minus_tiny"]),
          "How much of the missed coverage is this quirk, in the worlds where the true delta is 0: "
          + "; ".join("%s, %.0f of %.0f points of misses" % (n, 100 * rate(w, "ci_excl0_p_ns_end_at_zero"), 100 * (1 - rate(w, "ci_covers")))
                      for w, n in ((sharp, "sharp null"), (bal_est, "balanced data estimate"), (bal_pess, "balanced pessimistic"))) + ".",
          "**Why clear null is wrong too often** was not pinned down. Two likely contributors: the same stop-short-of-a-tie habit can leave the lower end too high "
          "(`tie_check.md` finds it for `reflect` vs `lmgame`), and the interval assumes the notebook shifts every reader's rate by the same amount, "
          "while these worlds multiply the rate (which piles more readers at zero).", "",
          "## How the made-up worlds were built", "",
          "Each study has the real plan's 72 readers: 24 per arm, with `reflect` and `lmgame` in 6 notebooks of 4. A reader's deaths are random counts (**Poisson**, the usual model for counting rare events) at "
          "base rate × its act count × effect × its notebook's quality (a random draw per notebook, as in `scripts/stage_c/exp_rehearsal.py`). `none` readers have no notebook, so they vary less. "
          "Each study then goes through the frozen functions (`compare`, `holm`, `cliff` from the hash-checked `study_analyze.py`). The script first checks that this wiring reproduces `analysis.md` on the real data.", "",
          "**Choices the frozen plan was silent on:**", "",
          "- **Base rate:** the real `none` readers' %d deaths in %d acts." % tuple(R["base"]),
          "- **Act counts:** resampled from the 24 real `none` readers, for every arm, unrelated to deaths. The real `reflect` arm had one very long session (191 acts), which is not modelled.",
          "- **No extra randomness (overdispersion):** plain Poisson is close enough. Real `none` readers with 0, 1, 2, 3+ deaths: %s. The model expects %s."
          % (", ".join(map(str, R["real_death_counts"])), ", ".join("%.1f" % x for x in R["model_death_counts"])),
          "- **Chain SD:** 0, then %.2f estimated from the data, then %.1f as a pessimistic value. The estimate asks how much more the 12 notebooks' death totals scatter than luck alone would give "
          "(chi-square, a standard scatter score, %.1f where luck alone averages %d; `reflect` alone gives SD %.2f, `lmgame` alone %.2f). "
          "It is post hoc and very rough: this much scatter would not be unusual with identical notebooks, so the true value could be near 0."
          % (est["sd"], R["pessimistic_sd"], est["chi_square"], est["df"], est["per_arm"]["reflect"]["sd"], est["per_arm"]["lmgame"]["sd"]),
          "- **Weak null:** shown both as the repo model has it and balanced to a true delta of 0 (see section 1). In the balanced rows both notebook arms are nudged.",
          "- **True delta:** over a new notebook and a new reader each time, computed from the model's rate distribution (checked against direct simulation), not from one study's 6 notebooks.",
          "- **Effect:** a constant multiplier on the `reflect` death rate, set separately for each chain SD.",
          "- **No invalid, zero-act, leaked or failed-writer runs:** memory-1's readers had none.",
          "- **Fewer shuffles:** %d per p-value (the real analysis used 100,000); the interval uses the frozen 4,000. The shuffle seed is the frozen one." % R["p_reps"],
          "- **Not done:** the rest of the §7 rehearsal (stops part-way, deliberately broken analyses, arm-balance table). Q3 asked only for the weak null on the frozen design."]
    return "\n".join(o) + "\n"


def main():
    sims = int(sys.argv[1]) if len(sys.argv) > 1 else SIMS
    t0 = time.time()
    tie = self_check()
    est = chain_sd_estimate()
    sds = [("none", 0.0), ("data estimate", est["sd"]), ("pessimistic", PESSIMISTIC_SD)]
    observed = (TOTAL[S.OURS][0] / TOTAL[S.OURS][1]) / BASE
    spec = [("null", "no effect", sd, label, 1.0, 1.0) for label, sd in sds]
    # same worlds, both notebook arms re-centred so that the true delta is exactly 0
    spec += [("null_balanced", "no effect, balanced", sd, label, ratio_for(sd, 0.0), ratio_for(sd, 0.0)) for label, sd in sds[1:]]
    spec += [("effect_sesoi", "delta -0.4", sd, label, ratio_for(sd, S.SESOI), 1.0) for label, sd in sds]
    spec += [("effect_observed", "observed ratio", sd, label, observed, 1.0) for label, sd in sds]
    worlds = []
    for kind, title, sd, label, ratio, lmgame_ratio in spec:
        name = "%s, chain differences: %s" % (title, label)
        worlds.append({"name": name, "label": LABELS.get((kind, label), name), "kind": kind, "chain_sd": sd, "ratio": ratio, "lmgame_ratio": lmgame_ratio,
                       "true_delta": round(true_delta(sd, ratio), 6) + 0.0, "true_delta_lmgame_vs_none": true_delta(sd, lmgame_ratio),
                       "true_delta_reflect_vs_lmgame": true_delta(sd, ratio, sd, lmgame_ratio)})
    with multiprocessing.Pool() as pool:
        for w in worlds:
            out = pool.map(simulate, [(w, k) for k in range(sims)], chunksize=5)
            w["results"] = {}
            for key in out[0]:
                p = sum(x[key] for x in out) / sims
                w["results"][key] = {"rate": p, "se": math.sqrt(p * (1 - p) / sims)}
            print("%-50s true delta %+.3f raw %.3f clear_null %.3f (%.0fs)" % (w["name"], w["true_delta"], w["results"]["raw_sig"]["rate"],
                                                                               w["results"]["clear_null"]["rate"], time.time() - t0), flush=True)
    none = [x for x in REAL if x[0] == S.NONE]
    model = [sum(math.exp(-BASE * n) * (BASE * n) ** k / math.factorial(k) for n in NONE_ACTS) for k in range(3)]
    R = {"sims": sims, "seed": SEED, "p_reps": P_REPS, "ci_reps": S.CI_REPS, "base": list(TOTAL[S.NONE]), "observed_ratio": observed, "pessimistic_sd": PESSIMISTIC_SD,
         "chain_sd_estimate": est, "real_death_counts": [sum(x[2] == k for x in none) for k in range(3)] + [sum(x[2] >= 3 for x in none)],
         "model_death_counts": model + [len(NONE_ACTS) - sum(model)], "real_tie_jump": tie, "worlds": worlds}
    with open(os.path.join(HERE, "weak_null.json"), "w") as f:
        json.dump(R, f, indent=1)
        f.write("\n")
    with open(os.path.join(HERE, "weak_null.md"), "w") as f:
        f.write(report(R))
    print("done in %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
