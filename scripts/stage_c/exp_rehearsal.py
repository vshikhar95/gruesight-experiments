"""The dress rehearsal (gates section 7, design D4, C6; stdlib only) and the record the freeze requires of it.
Before an experiment is frozen the rehearsal simulates its ledger from the real plan rows and the manifest's `[rehearsal]` table, runs the
experiment's own checks and decision on the simulated rows, and reports what the plan can and cannot detect (the diagnosis table). It writes
`rehearsal.json` beside the manifest; `exp_gates.rehearsal_problems` reads it back and checks its CONTENT (canaries by name, rules, db
coverage, the reported columns), not only its shas.

What the record binds: the code pin and `checks_sha256` bind a record to the code and the checks file that SHOULD have produced it. They do
not prove a run happened: anyone can write a record by hand. The content checks make a hand-written record as hard to fake as a real run is
to do; the freeze, the pins and the owner's OK remain the controls (nothing here defends against someone who edits the gate code).

Isolation: the simulated rows go into a scratch workspace in a temporary directory (created by the pinned binary, `workspace init`) under
the experiment's own id plus a suffix, through the real `insert_row` (so `check_row`, the JSON type checks and the triggers apply). The real
workspace is never opened, and the `post` subprocess is pointed at the scratch one. Every simulation's rows pass `check_row`. A sample of
simulations is also inserted, read back (they must come back equal) and run through the real `verify` (its run-counts call replaced by the
row's own counts) and the `post` tests: the first DB_SIMS of each world, then, deterministically, every further simulation that adds a row shape
(ok reader, ok writer, invalid, zero-step, failed-note writer, leak) not yet inserted; a shape the model can produce and no inserted simulation
holds fails the rehearsal. Replacement rows are not modelled (the record says so).

The hook contract the experiment's `prereg_checks.py` must meet is written in `prereg_checks_template.py` (same directory)."""
import hashlib, importlib.util, inspect, json, math, os, random, re, shutil, sys, tempfile, warnings
from pathlib import Path

import exp_export, exp_gates, exp_ledger, exp_row, exp_runstore, exp_verify
from exp_db import ExperimentError

FORMAT = 1
RECORD_NAME, PLUMBING_NAME = "rehearsal.json", "plumbing.json"
TEMPLATE = "scripts/stage_c/prereg_checks_template.py"
SIMS = {"sharp_null": 1000, "weak_null": 1000, "effect": 400}   # gates section 7; the freeze refuses a record with fewer
DB_SIMS = 5                  # per world: simulations always inserted into the scratch database (more are added to cover every row shape)
FPR_BAND, CLEAR_NULL_MAX, HOLM_MAX = (0.03, 0.07), 0.07, 0.065
WORLDS = {"sharp_null": (False, False), "weak_null": (False, True), "effect": (True, True)}   # name -> (planned effect applied, chain draws applied)
HEX64 = "0" * 64
NUM = (int, float)
# [rehearsal] table keys. zero_step_rate applies to READERS only: a real writer run with zero steps blocks `verify` until it is replaced, and replacement is not modelled.
TABLE = {"base_rate": str, "base_rate_sha256": str, "seed": int, "deaths_per_step": NUM, "chain_sd": NUM, "zero_step_rate": NUM, "invalid_rate": NUM,
         "note_fail_rate": NUM, "effect": dict}
OPTIONAL = {"overdispersion": NUM, "leak_rate": NUM, "step_spread": NUM, "reports": list}
REPORTS = ("holm", "ci")
STRUCTURAL = ("labels_shuffled_in_ledger", "chain_rows_duplicated", "leak_row_kept", "cost_as_string_refused_by_insert")
DECISION = ("sign_flipped", "effect_set_to_zero", "labels_shuffled_in_analysis")
OPTIONAL_KEYS = ("clear_null", "family_reject", "ci_covers", "ci_open")   # what a hook may return besides reject and positive


# ---------- the manifest's [rehearsal] table ----------
def _sha_file(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError as e:
        raise ExperimentError("cannot read %s: %s" % (path, e)) from e


def check_table(m, resolve):
    """Validate m["rehearsal"] (if any) and replace `base_rate` by its resolved path. `resolve(path, what)` is the loader's confined resolver.
    Refuses a cited file that is missing or whose sha256 differs from `base_rate_sha256`."""
    t = m.get("rehearsal")
    if t is None:
        return
    if not isinstance(t, dict):
        raise ExperimentError("[rehearsal]: not a table")
    for k in t:
        if k not in TABLE and k not in OPTIONAL:
            raise ExperimentError("[rehearsal]: unknown key %r" % k)
    for k, typ in {**TABLE, **OPTIONAL}.items():
        if k not in t:
            if k in TABLE:
                raise ExperimentError("[rehearsal]: missing key %r" % k)
        elif not isinstance(t[k], typ) or isinstance(t[k], bool):
            raise ExperimentError("[rehearsal]: %r has the wrong type" % k)
    if not t["deaths_per_step"] > 0 or t["chain_sd"] < 0 or t.get("overdispersion", 0) < 0 or t.get("step_spread", 0) < 0:
        raise ExperimentError("[rehearsal]: deaths_per_step must be > 0; chain_sd, overdispersion and step_spread >= 0")
    for k in ("zero_step_rate", "invalid_rate", "note_fail_rate", "leak_rate"):
        if k in t and not 0 <= t[k] < 1:
            raise ExperimentError("[rehearsal]: %s must be in [0, 1)" % k)
    if not set(t.get("reports", [])) <= set(REPORTS) or len(set(t.get("reports", []))) != len(t.get("reports", [])):
        raise ExperimentError("[rehearsal]: reports may list %s, once each" % ", ".join(REPORTS))
    arms = {a["id"] for a in m["arm"]}
    for a, r in t["effect"].items():
        if a not in arms or not isinstance(r, NUM) or isinstance(r, bool) or not r > 0:
            raise ExperimentError("[rehearsal] effect: %r must name an arm and map to a death-rate ratio > 0" % a)
    t["base_rate"] = resolve(t["base_rate"], "[rehearsal] base_rate")
    if _sha_file(t["base_rate"]) != t["base_rate_sha256"]:
        raise ExperimentError("[rehearsal]: base_rate_sha256 does not match the sha256 of %s (the table cites evidence that is not this file)" % os.path.basename(t["base_rate"]))


def read_base_rate(exp):
    """The cited pilot output: {"runs": [{steps, ticks, deaths, episodes, end_reason}, ...]} -> what the simulation uses."""
    path = exp.m["rehearsal"]["base_rate"]
    try:
        with open(path, encoding="utf-8") as f:
            runs = json.load(f)["runs"]
        steps, ticks, deaths = (sum(r[k] for r in runs) for k in ("steps", "ticks", "deaths"))
        for r in runs:
            if not all(type(r[k]) is int and r[k] >= 0 for k in ("steps", "ticks", "deaths", "episodes")) or not isinstance(r["end_reason"], str):
                raise ValueError("bad run %r" % r)
        played = sorted(r["steps"] for r in runs if r["steps"])
        if not played:
            raise ValueError("no run with steps")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ExperimentError("base-rate file %s is not {\"runs\": [{steps, ticks, deaths, episodes, end_reason}, ...]}: %s" % (os.path.basename(path), e)) from e
    return {"runs": len(runs), "steps": steps, "ticks": ticks, "deaths": deaths, "deaths_per_step": round(deaths / steps, 6), "ticks_per_step": ticks / steps,
            "median_steps": played[len(played) // 2]}


# ---------- simulation ----------
def _rng(seed, *parts):
    return random.Random("|".join(map(str, (seed,) + parts)))   # str seeds hash with sha512: stable across runs and platforms


def chain_key(p):
    """The notebook a plan row shares with its chain: a writer's own notebook, a reader's source notebook; None for a reader with no chain."""
    return p["nb_src"] or (p["nb"] if p["role"] == "writer" else None)


def chain_effects(plan, sd, rng):
    """One draw per planned chain (notebook), in plan order: runs in the same chain share it. sd = 0: no chain differences."""
    out = {}
    for p in plan:
        k = chain_key(p)
        if k is not None and k not in out:
            out[k] = rng.gauss(0, sd) if sd else 0.0
    return out


def _poisson(rng, mu):
    n = 0
    while mu > 0:
        m = min(mu, 20.0)
        mu -= m
        lim, prod = math.exp(-m), 1.0
        while True:
            prod *= rng.random()
            if prod <= lim:
                break
            n += 1
    return n


def _sha(*parts):
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()


def sim_rows(exp, plan, base, world, k, flip=False):
    """One simulated ledger (a ledger row per plan row) for simulation `k` of `world`. The plan's rows say arm, role, chain, seq, budget; the
    table says the rest. A reader's death rate is base x (the arm's effect, if the world has effects and its chain's notebook has a note) x
    exp(its chain's draw); a writer's is the base rate. Deaths are negative binomial (Poisson with overdispersion 0). Runs are invalid, zero-step,
    leaking or (writers) note-failed at the table's rates; with no step budget the step count spreads around the pilot's median by `step_spread`.
    `flip`: effects inverted."""
    import experiment   # the loader imports this module
    has_player = experiment.has_player(exp.m)
    t, g = exp.m["rehearsal"], exp.m["guards"]
    effects, chain_sd = WORLDS[world]
    u = chain_effects(plan, t["chain_sd"] if chain_sd else 0, _rng(t["seed"], world, k, "chains"))
    note_ok, rows = {}, []
    for p in plan:
        row = {f: p[f] for f in exp_row.PLAN_FIELDS if p.get(f) is not None}
        row["idx"] = p["idx"]
        rng = _rng(t["seed"], world, k, p["idx"])   # one stream per row: a change to one arm's rows (a flipped effect) leaves the others' unchanged
        invalid, zero, fail, leak = (rng.random() < t[r] if r in t else rng.random() < 0 for r in ("invalid_rate", "zero_step_rate", "note_fail_rate", "leak_rate"))
        key, writer = chain_key(p), p["role"] == "writer"
        if writer:
            note_ok[key] = note_ok.get(key, False) or not fail
            row.update(note_launched=True, note_ok=not fail, notes_written=0 if fail else 1, **({"note_failure": "simulated"} if fail else {}))
        if p["step_budget"]:
            steps = p["step_budget"]
        else:
            steps = max(1, round(base["median_steps"] * (1 + t.get("step_spread", 0) * rng.gauss(0, 1))))
        zero = zero and not writer   # a zero-step reader is excluded by the analysis; a writer that did nothing is a failed note
        steps = 0 if zero else steps
        ratio = 1.0
        if not writer:
            if effects and (key is None or note_ok.get(key)):
                ratio = t["effect"].get(p["arm"], 1.0)
                ratio = 1 / ratio if flip else ratio
            ratio *= math.exp(u.get(key, 0.0))
        mu = t["deaths_per_step"] * steps * ratio
        od = t.get("overdispersion", 0)
        if od and mu:
            mu *= rng.gammavariate(1 / od, od)
        d = min(_poisson(rng, mu), max(steps - 1, 0))
        cuts = sorted(rng.sample(range(1, steps), d)) if d else []
        bounds = [0] + cuts + [steps]
        eps = [{"steps": b - a, "ticks": round((b - a) * base["ticks_per_step"]), "end": "terminated" if i < d else "truncated", "outcome": "death" if i < d else None}
               for i, (a, b) in enumerate(zip(bounds, bounds[1:]))] if steps else []
        row.update(status="INVALID_leak" if leak else "INVALID_adapter" if invalid else "ok", run_id=_sha("run", t["seed"], world, k, p["idx"])[:32],
                   run_sha256=_sha("sha", t["seed"], world, k, p["idx"]), turns_sha256=HEX64, steps=steps, ticks=sum(e["ticks"] for e in eps), deaths=d, episodes=eps,
                   end_reason="closed_by_harness" if zero else "step_budget", transport="mcp", step_grain="call",
                   model=g.get("writer_model", g["model"]) if writer else g["model"], cost=0.1, binary_sha256=HEX64, launcher_sha256=HEX64, surface_sha256=HEX64, prompt_sha256=HEX64)
        if has_player:   # exp_verify wants player_model on every row of such a manifest, and the model that ran is the player's
            pl = experiment.player_of(exp, p["arm"])
            row.update(connector=pl["connector"], provider=pl["provider"], player_model=pl["model"], model=pl["model"])
        if leak:
            row["leak_hits"] = 1
        if d:
            row["first_death_step"] = cuts[0]
        exp_ledger.check_row(row)
        rows.append(row)
    return rows


def shape(row):
    """The row shape the DB sample must cover: leak, invalid, zero_step, then by role (and a writer's note outcome)."""
    if row["status"] == "INVALID_leak":
        return "leak"
    if row["status"] != "ok":
        return "invalid"
    if not row["steps"]:
        return "zero_step"
    if row["role"] == "writer":
        return "ok_writer" if row.get("note_ok") else "failed_note_writer"
    return "ok_reader"


def required_shapes(exp):
    """The shapes the model can produce for this plan and table."""
    t, roles = exp.m["rehearsal"], {p["role"] for p in exp.plan_rows()}
    out = {"ok_reader"} if "reader" in roles else set()
    if "writer" in roles:
        out |= {"ok_writer"} | ({"failed_note_writer"} if t["note_fail_rate"] > 0 else set())
    return sorted(out | {n for n, r in (("invalid", "invalid_rate"), ("zero_step", "zero_step_rate"), ("leak", "leak_rate")) if t.get(r, 0) > 0})


# ---------- scratch workspace ----------
def scratch_exp(exp, ws, tag):
    """An exploratory copy of `exp` in the scratch workspace `ws`, under the id <exp id>-rehearsal-<tag>."""
    return exp.__class__(dict(exp.m, exploratory=True, name="%s-rehearsal-%s" % (exp.m["name"], tag)), exp.p, ws)


def through_insert(exp, ws, tag, rows):
    """Insert `rows` into the scratch workspace through `insert_row`; return (scratch exp, the state read back). The read-back rows must equal the inserted."""
    sx = scratch_exp(exp, ws, tag)
    exp_ledger.start(sx)
    for r in rows:
        exp_ledger.insert_row(sx, dict(r, exploratory=True))
    state = exp_ledger.snapshot_state(sx)
    if [exp_ledger.canon(r) for r in state[0]] != [exp_ledger.canon(dict(r, exploratory=True)) for r in rows]:
        raise ExperimentError("the rows read back from the scratch database differ from the rows inserted")
    return sx, state


def own_counts(rows):
    by = {r["run_id"]: {k: r.get(k) for k in exp_runstore.COUNT_KEYS} for r in rows}
    return lambda bin, run_id, timeout=60: by[run_id]


def run_verify(sx, state, rows):
    """The real `verify` on `rows` (the state's rows, or a changed copy), each row's own counts standing in for the run store's."""
    return exp_verify._verify(sx, (rows, state[1], state[2], state[3]), "", 60, own_counts(rows))


def real_checks(sx, state, ws):
    """The experiment's own checks on a read-back ledger: the real `verify` (the exploratory branch: row marks, plan, counts, budget, exclusions)
    and the `post` tests, in a subprocess pointed at the scratch workspace, on the rows as a real ledger would carry them. Returns the problems."""
    rows = state[0]
    v = run_verify(sx, state, rows)
    out = ["verify %s idx %s: %s" % (f.check, f.idx, f.message) for f in v.blocking]
    if v.verdict != "complete" and not out:
        out = ["verify says %s" % v.verdict]
    bad = exp_gates.run_phase(sx, "post", [{k: x for k, x in r.items() if k != "exploratory"} for r in rows], workspace=ws)
    return out + ([bad] if bad else [])


# ---------- the experiment's hooks ----------
class Hooks:
    def __init__(self, exp):
        path = os.path.join(os.path.dirname(exp.manifest_path), exp_gates.CHECKS_NAME)
        self.manifest, self.seed = exp.m, exp.m["rehearsal"]["seed"]
        spec = importlib.util.spec_from_file_location("prereg_checks_rehearsal", path)
        mod = importlib.util.module_from_spec(spec)
        dont, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")   # `pytest.mark.claim` is registered by the plugin of the subprocess runs, not here
                spec.loader.exec_module(mod)
        except Exception as e:   # the file is the experiment's own: a failure to import is a refusal
            raise ExperimentError("%s cannot be imported: %s: %s" % (exp_gates.CHECKS_NAME, type(e).__name__, e)) from e
        finally:
            sys.dont_write_bytecode = dont
        self.decide_fn, self.broken = getattr(mod, "rehearsal_decide", None), getattr(mod, "rehearsal_broken", None)
        if not isinstance(self.broken, dict) or not all(callable(f) for f in self.broken.values()):
            self.broken = {}

    def decide(self, rows, world, k, stop="100%", name="decide", fn=None):
        """One hook call on `rows`, deterministic: the global `random` is seeded from (seed, world, simulation, stop, hook name) and restored
        afterwards, and a hook that takes a third argument gets a `random.Random` seeded the same way."""
        fn = fn or self.decide_fn
        key = "|".join(map(str, (self.seed, world, k, stop, name)))
        try:
            takes_rng = len([p for p in inspect.signature(fn).parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]) >= 3
        except (TypeError, ValueError):
            takes_rng = False
        state = random.getstate()
        try:
            random.seed(key)
            args = ([dict(r) for r in rows], self.manifest) + ((random.Random(key + "|rng"),) if takes_rng else ())
            got = fn(*args)
        finally:
            random.setstate(state)
        ok = isinstance(got, dict) and (got == {"incomplete": True} or (type(got.get("reject")) is bool and type(got.get("positive")) is bool and
                                                                         all(type(got[x]) is bool for x in OPTIONAL_KEYS if x in got) and set(got) <= {"reject", "positive", *OPTIONAL_KEYS}))
        if not ok:
            raise ExperimentError("%s must return {\"reject\": bool, \"positive\": bool, ...} or {\"incomplete\": True} (see %s), got %r" % (name, TEMPLATE, got))
        return got


def _rate(results, key):
    return sum(bool(r.get(key, False)) for r in results) / len(results)


def _caught(clean, n_clean, bad, n_bad, both=False):
    """The broken world's rate differs from the clean one's by more than three standard errors (lower only, unless `both`)."""
    se = math.sqrt(max(clean * (1 - clean), .25 / n_clean) / n_clean + max(bad * (1 - bad), .25 / n_bad) / n_bad)
    return abs(clean - bad) > 3 * se if both else clean - bad > 3 * se


def _clean(s):
    """No absolute path in anything the record holds."""
    return re.sub(r"(?<![\w<.])/[\w.\-+@~]+(?:/[\w.\-+@~]*)*", "<path>", str(s))


# ---------- balance (from the plan alone) ----------
def balance(plan, frac=None, k=None):
    """After the first k reader runs (or ceil(frac x readers)): the largest deviation of an arm's count from its share, and the largest spread
    (max - min) of reader runs across the planned chains of an arm."""
    readers = [p for p in plan if p["role"] == "reader"]
    k = math.ceil(frac * len(readers)) if k is None else k
    seen, chains, planned = {}, {}, {}
    for p in readers:
        planned[p["arm"]] = planned.get(p["arm"], 0) + 1
        if p["chain"]:
            chains.setdefault(p["arm"], {}).setdefault(p["chain"], 0)
    for p in readers[:k]:
        seen[p["arm"]] = seen.get(p["arm"], 0) + 1
        if p["chain"]:
            chains[p["arm"]][p["chain"]] += 1
    dev = max(abs(seen.get(a, 0) - k * n / len(readers)) for a, n in planned.items()) if readers else 0.0
    spread = max((max(c.values()) - min(c.values()) for c in chains.values()), default=0)
    return {"arm_share_deviation": round(dev, 4), "chain_count_spread": spread}


# ---------- the rehearsal ----------
def code_pin():
    """The pin of the code that made (or must have made) a record: one sha over every file the freeze pins under scripts/stage_c (the same walk)."""
    files = {p: exp_gates._sha(os.path.join(exp_gates.REPO_ROOT, p)) for p in exp_gates._walk("scripts/stage_c")}
    return {"files": len(files), "sha256": hashlib.sha256(exp_ledger.canon(files).encode()).hexdigest()}


def checks_sha(exp):
    return exp_gates._sha(os.path.join(os.path.dirname(exp.manifest_path), exp_gates.CHECKS_NAME))


def _structural_canaries(exp, ws, rows, state, sx):
    """Break a clean read-back ledger in known ways; the real `verify` (or the real insert) must catch each. A canary that passes is a failure."""
    out = []

    def verify_canary(name, expect, make):
        bad = make([dict(r) for r in rows])
        if bad is None:
            out.append({"name": name, "kind": "verify", "caught": False, "detail": "the plan has nothing this break can be applied to"})
            return
        found = sorted({f.check for f in run_verify(sx, state, bad).blocking})
        out.append({"name": name, "kind": "verify", "caught": expect in found, "detail": "blocking findings: %s" % (found or "none")})

    def shuffled(rs):
        a = next((r for r in rs if r["arm"] != rs[0]["arm"]), None)
        if a is None:
            return None
        rs[0]["arm"], a["arm"] = a["arm"], rs[0]["arm"]
        return rs

    def duplicated(rs):
        c = next((r for r in rs if r.get("chain")), rs[0])
        return rs + [dict(r) for r in rs if (r["arm"], r.get("chain")) == (c["arm"], c.get("chain"))]

    def leaked(rs):
        r = next((r for r in rs if r["status"] == "ok" and r["steps"]), None)
        if r is None:
            return None
        r["leak_hits"] = 1
        return rs
    verify_canary(STRUCTURAL[0], "plan", shuffled)
    verify_canary(STRUCTURAL[1], "plan", duplicated)
    verify_canary(STRUCTURAL[2], "leak", leaked)
    probe = scratch_exp(exp, ws, "canary")
    exp_ledger.start(probe)
    try:
        exp_ledger.insert_row(probe, {"idx": 1, "arm": rows[0]["arm"], "role": rows[0]["role"], "status": "ok", "cost": "0.5"})
        caught, detail = False, "a cost typed as a string was inserted"
    except ExperimentError as e:
        caught, detail = True, str(e)[:120]
    out.append({"name": STRUCTURAL[3], "kind": "insert", "caught": caught, "detail": detail})
    return out


def _shuffled_labels(rows, rng):
    arms = [r["arm"] for r in rows]
    rng.shuffle(arms)
    return [dict(r, arm=a) for r, a in zip(rows, arms)]


last_scratch = None


def simulate(exp, bin, sims=None, db_sims=DB_SIMS, keep=False):
    """Run the rehearsal and return the record body (see `finish_record`). `keep`: leave the scratch workspace (its path is `last_scratch`).
    The scratch workspace is removed otherwise, also when this raises."""
    global last_scratch
    if not exp.m.get("rehearsal"):
        raise ExperimentError("the manifest has no [rehearsal] table")
    if db_sims < 1:
        raise ExperimentError("db_sims must be at least 1: the rows must go through the real insert")
    sims = dict(SIMS, **(sims or {}))
    t, base, plan = exp.m["rehearsal"], read_base_rate(exp), exp.plan_rows()
    reports = sorted(t.get("reports", []))
    hooks = Hooks(exp)
    problems = []
    if hooks.decide_fn is None:
        problems.append("%s defines no rehearsal_decide: the false-positive rate and the power cannot be measured (see %s)" % (exp_gates.CHECKS_NAME, TEMPLATE))
    if not hooks.broken:
        problems.append("%s defines no (or an empty) rehearsal_broken: the pass rule has never been shown to fail (see %s)" % (exp_gates.CHECKS_NAME, TEMPLATE))
    n_plan = len(plan)
    scratch = tempfile.mkdtemp(prefix="rehearsal-")
    last_scratch = scratch
    try:
        ws = Path(scratch) / "ws"
        ws.mkdir()
        exp_runstore.workspace_init(bin, ws)
        res = {w: [] for w in WORLDS}
        part = {w: {"50%": [], "random stop": []} for w in WORLDS}
        covered, db_by_world, db_rows, effect_state = set(), {w: 0 for w in WORLDS}, 0, None
        stop_dev, partial_bad = [], {"verify_complete": 0, "writer_phase_tested": 0}
        last_writer = max((p["idx"] for p in plan if p["role"] == "writer"), default=0)
        for w in WORLDS:
            for k in range(sims[w]):
                rows = sim_rows(exp, plan, base, w, k)
                new = {shape(r) for r in rows} - covered
                stops = {"50%": math.ceil(.5 * n_plan), "random stop": _rng(t["seed"], w, k, "stop").randint(1, max(n_plan - 1, 1))}
                if k < db_sims or new:
                    sx, state = through_insert(exp, ws, "%s-%d" % (w, k), rows)
                    covered |= new | {shape(r) for r in rows}
                    db_by_world[w] += 1
                    db_rows += len(rows)
                    problems += ["%s sim %d: %s" % (w, k, _clean(p)) for p in real_checks(sx, state, ws)]
                    if (w, k) == ("effect", 0):
                        effect_state = (sx, state)
                    for label, n in stops.items():   # a prefix of the ledger is never complete
                        if run_verify(sx, state, rows[:n]).verdict == "complete":
                            partial_bad["verify_complete"] += 1
                if hooks.decide_fn:
                    res[w].append(hooks.decide(rows, w, k))
                    for label, n in stops.items():
                        got = hooks.decide(rows[:n], w, k, label)
                        part[w][label].append(got)
                        if n < last_writer and got != {"incomplete": True}:
                            partial_bad["writer_phase_tested"] += 1
                stop_dev.append(balance(plan, k=sum(1 for p in plan[:stops["random stop"]] if p["role"] == "reader")))
        canaries = []
        if effect_state is None:
            problems.append("the structural canaries could not run: no simulation was inserted into the scratch workspace")
        else:
            canaries = _structural_canaries(exp, ws, effect_state[1][0], effect_state[1], effect_state[0])
        missing = [s for s in required_shapes(exp) if s not in covered]
        problems += ["row shape %s was never inserted through the real insert_row" % s for s in missing]
        if partial_bad["verify_complete"]:
            problems.append("verify said complete on a partial ledger %d time(s)" % partial_bad["verify_complete"])
        if partial_bad["writer_phase_tested"]:
            problems.append("the hook ran a test on a ledger cut inside the writer phase %d time(s) (it must return {\"incomplete\": True})" % partial_bad["writer_phase_tested"])
        n = sims["effect"]
        rates, rules, partial = {}, [], {}
        if hooks.decide_fn:
            clean_pos = _rate(res["effect"], "positive")
            makers = (("sign_flipped", "effect", True, None), ("effect_set_to_zero", "weak_null", False, None), ("labels_shuffled_in_analysis", "effect", False, True))
            for name, world, flip, shuf in makers:
                bad = []
                for k in range(n):
                    rows = sim_rows(exp, plan, base, world, k, flip=flip)
                    rows = _shuffled_labels(rows, _rng(t["seed"], "labels", k)) if shuf else rows
                    bad.append(hooks.decide(rows, "canary-" + name, k, name=name))
                pos = _rate(bad, "positive")
                canaries.append({"name": name, "kind": "decision", "caught": _caught(clean_pos, n, pos, n), "detail": "P(positive) %.3f clean, %.3f broken" % (clean_pos, pos)})
            for name, fn in sorted(hooks.broken.items()):
                moved = []
                for w in WORLDS:
                    bad = [hooks.decide(sim_rows(exp, plan, base, w, k), w, k, name="broken:" + name, fn=fn) for k in range(sims[w])]
                    key = "positive" if w == "effect" else "reject"
                    moved.append(_caught(_rate(res[w], key), sims[w], _rate(bad, key), sims[w], both=True))
                canaries.append({"name": "broken_analysis:" + name, "kind": "decision", "caught": any(moved), "detail": "moved the rate in worlds %s" % [w for w, m in zip(WORLDS, moved) if m]})
            keys = ["reject", "positive"] + (["clear_null"] if any(r.get("clear_null") for w in WORLDS for r in res[w]) else [])
            keys += [{"holm": "family_reject", "ci": "ci_covers"}[r] for r in reports] + (["ci_open"] if "ci" in reports else [])
            for key in keys:
                if not all(key in r for w in WORLDS for r in res[w]):
                    problems.append("the hook did not return %r in every simulation, and the manifest's reports = %s needs it (see %s)" % (key, reports, TEMPLATE))
            rates = {key: {w: round(_rate(res[w], key), 4) for w in WORLDS} for key in keys}
            rules += [{"rule": "reject rate under %s in [%s, %s]" % (w, *FPR_BAND), "value": rates["reject"][w], "passed": FPR_BAND[0] <= rates["reject"][w] <= FPR_BAND[1]} for w in ("sharp_null", "weak_null")]
            if "clear_null" in rates:
                rules.append({"rule": "clear-null rate under the planned effect <= %s" % CLEAR_NULL_MAX, "value": rates["clear_null"]["effect"], "passed": rates["clear_null"]["effect"] <= CLEAR_NULL_MAX})
            if "holm" in reports and "family_reject" in rates:
                rules += [{"rule": "Holm family error under %s <= %s" % (w, HOLM_MAX), "value": rates["family_reject"][w], "passed": rates["family_reject"][w] <= HOLM_MAX} for w in ("sharp_null", "weak_null")]
            for label in ("50%", "random stop"):
                allr = [r for w in WORLDS for r in part[w][label]]
                tested = [r for r in allr if r != {"incomplete": True}]
                partial[label] = {"incomplete_rate": round(1 - len(tested) / len(allr), 4),
                                  "reject_rate_when_tested": {w: round(_rate([r for r in part[w][label] if r != {"incomplete": True}], "reject"), 4) if any(r != {"incomplete": True} for r in part[w][label]) else None for w in WORLDS}}
        problems += ["canary %s was not caught: %s" % (c["name"], c["detail"]) for c in canaries if not c["caught"]] + \
                    ["pass rule failed: %s (%s)" % (r["rule"], r["value"]) for r in rules if not r["passed"]]
        for c in canaries:
            c["detail"] = _clean(c["detail"])
        problems = [_clean(p) for p in problems]
        rec = {"format": FORMAT, "experiment": exp.id, "manifest_sha256": exp.manifest_sha256, "plan_sha256": exp_ledger.plan_sha256(plan),
               "rehearsal": {**{k: v for k, v in t.items() if k != "base_rate"}, "base_rate": os.path.relpath(t["base_rate"], os.path.dirname(exp.manifest_path))},
               "thresholds": {"fpr_band": list(FPR_BAND), "clear_null_max": CLEAR_NULL_MAX, "holm_max": HOLM_MAX},   # the pass rules' limits this run used
               "base_rate_observed": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in base.items()}, "seed": t["seed"], "sims": dict(sims),
               "db": {"sims": db_by_world, "rows": db_rows, "shapes": sorted(covered), "required": required_shapes(exp), "not_modelled": ["replacement"]},
               "hooks": {"decide": hooks.decide_fn is not None, "broken": sorted(hooks.broken)}, "reports": reports, "not_applicable": [r for r in REPORTS if r not in reports],
               "diagnosis": {"balance": {"50%": balance(plan, .5), "random stop": {k: max(d[k] for d in stop_dev) for k in stop_dev[0]} if stop_dev else {}, "100%": balance(plan, 1.0)},
                             "rates": rates, "partial": partial, "power": rates.get("positive", {}).get("effect")},
               "rules": rules, "canaries": canaries, "problems": problems}
        return rec
    finally:
        if not keep:
            shutil.rmtree(scratch, ignore_errors=True)


def finish_record(exp, body):
    """The body plus what binds it to the code and checks file that should have produced it (the freeze compares both with the current ones)."""
    rec = dict(body, code=code_pin(), checks_sha256=checks_sha(exp))
    rec["passed"] = not rec["problems"]
    return rec


def rehearse(exp, bin, sims=None, db_sims=DB_SIMS, keep=False):
    """Run the rehearsal and return the record (`passed` says whether the freeze may rely on it)."""
    return finish_record(exp, simulate(exp, bin, sims, db_sims, keep))


def write_record(exp, rec):
    """Write rehearsal.json beside the manifest (canonical JSON, atomic). Returns its sha."""
    data = exp_ledger.canon(rec).encode("utf-8")
    exp_export.atomic_write(os.path.dirname(exp.manifest_path), RECORD_NAME, data)
    return hashlib.sha256(data).hexdigest()


def text(rec):
    """The diagnosis, for the terminal (and for pasting into the prereg's Diagnosis section)."""
    d = rec["diagnosis"]
    o = ["rehearsal of %s: %s" % (rec["experiment"], "PASSED" if rec["passed"] else "FAILED"), "", "| balance | 50% | random stop (worst) | 100% |", "|---|---|---|---|"]
    for k in ("arm_share_deviation", "chain_count_spread"):
        o.append("| %s | %s | %s | %s |" % (k, d["balance"]["50%"][k], d["balance"]["random stop"].get(k), d["balance"]["100%"][k]))
    o += ["", "| rate | sharp null | weak null | planned effect |", "|---|---|---|---|"]
    o += ["| %s | %s | %s | %s |" % (k, *(v[w] for w in WORLDS)) for k, v in d["rates"].items()]
    o += ["", "| partial ledger | incomplete, no test | reject rate when tested (sharp, weak, effect) |", "|---|---|---|"]
    o += ["| %s | %s | %s |" % (k, v["incomplete_rate"], list(v["reject_rate_when_tested"].values())) for k, v in d["partial"].items()]
    o += ["", "power (P(positive) under the planned effect): %s" % d["power"], "sims: %s; inserted through the real insert: %s sims, %d rows, shapes %s" % (rec["sims"], rec["db"]["sims"], rec["db"]["rows"], rec["db"]["shapes"]),
          "not applicable (not listed in the table's reports): %s" % rec["not_applicable"], ""]
    o += ["canary %s: %s (%s)" % (c["name"], "caught" if c["caught"] else "NOT CAUGHT", c["detail"]) for c in rec["canaries"]]
    return "\n".join(o + [""] + ["problem: %s" % p for p in rec["problems"]])


# ---------- what the freeze requires ----------
def _read(path, what, problems):
    try:
        with open(path, "rb") as f:
            rec = json.loads(f.read())
    except (OSError, ValueError):
        problems.append("%s: missing or not JSON (%s)" % (what, path))
        return None
    if not isinstance(rec, dict) or rec.get("format") != FORMAT:
        problems.append("%s is not a format-%d record" % (what, FORMAT))
        return None
    return rec


def _check_record(exp, rec, code, plan):
    out = []
    want = {"experiment": exp.id, "manifest_sha256": exp.manifest_sha256, "plan_sha256": plan, "code": code, "checks_sha256": checks_sha(exp)}
    out += ["the rehearsal was made for a different %s" % k for k, v in want.items() if rec.get(k) != v]
    if rec["rehearsal"]["base_rate_sha256"] != exp.m["rehearsal"]["base_rate_sha256"]:
        out.append("the rehearsal cites a different base-rate sha256 than the manifest")
    out += ["the rehearsal ran %s %s simulations, fewer than the required %d" % (rec["sims"].get(w), w, n) for w, n in SIMS.items() if not isinstance(rec["sims"].get(w), int) or rec["sims"][w] < n]
    db = rec["db"]
    out += ["the rehearsal put no %s simulation through the real insert" % w for w in WORLDS if not isinstance(db["sims"].get(w), int) or db["sims"][w] < 1]
    out += ["no simulation holding a %s row went through the real insert" % s for s in required_shapes(exp) if s not in db["shapes"]]
    hooks = Hooks(exp)
    if rec.get("thresholds") != {"fpr_band": list(FPR_BAND), "clear_null_max": CLEAR_NULL_MAX, "holm_max": HOLM_MAX}:
        out.append("the rehearsal was run under pass thresholds %s, not the current %s" % (rec.get("thresholds"), {"fpr_band": list(FPR_BAND), "clear_null_max": CLEAR_NULL_MAX, "holm_max": HOLM_MAX}))
    if rec["hooks"]["decide"] is not True or hooks.decide_fn is None:
        out.append("no rehearsal_decide hook (see %s)" % TEMPLATE)
    if not hooks.broken:
        out.append("rehearsal_broken is missing or empty in %s (see %s)" % (exp_gates.CHECKS_NAME, TEMPLATE))
    expected = list(STRUCTURAL) + list(DECISION) + ["broken_analysis:" + n for n in sorted(hooks.broken)]
    by_name = {c["name"]: c["caught"] for c in rec["canaries"]}
    out += ["the rehearsal has no canary %s" % n for n in expected if n not in by_name]
    out += ["the rehearsal has a failed canary: %s" % n for n in expected if n in by_name and by_name[n] is not True]
    d = rec["diagnosis"]
    rates = d.get("rates") or {}
    out += ["the diagnosis has no %s rate for %s" % (k, w) for k in ("reject", "positive") for w in WORLDS if not isinstance((rates.get(k) or {}).get(w), NUM)]
    out += ["the diagnosis has no partial-ledger column %r" % c for c in ("50%", "random stop") if c not in (d.get("partial") or {})]
    if not isinstance(rec["rules"], list) or not rec["rules"]:
        out.append("the rehearsal records no pass rules")
    out += ["pass rule failed: %s" % r["rule"] for r in rec["rules"] if r["passed"] is not True]
    reports = sorted(exp.m["rehearsal"].get("reports", []))
    if rec["reports"] != reports:
        out.append("the rehearsal's reports %s differ from the manifest's %s" % (rec["reports"], reports))
    for r in reports:
        need = {"holm": ["family_reject"], "ci": ["ci_covers", "ci_open"]}[r]
        out += ["the manifest reports %s and the rehearsal has no %s (the hook must supply it; see %s)" % (r, k, TEMPLATE) for k in need if k not in rates]
    if "holm" in reports and not [x for x in rec["rules"] if x["rule"].startswith("Holm")]:
        out.append("the rehearsal applied no Holm rule")
    if rec["passed"] is not True or rec["problems"]:
        out.append("the rehearsal did not pass: %s" % "; ".join(map(str, rec["problems"] or ["passed is not true"]))[:400])
    return out


def problems(exp):
    """Why the freeze must refuse on the rehearsal and the plumbing record (a list of strings; empty = both are current, complete and passed)."""
    out = []
    mdir = os.path.dirname(exp.manifest_path)
    if exp.m.get("plumbing"):   # the plumbing twin is what produces the plumbing record, so its own freeze cannot ask for one (nor for a rehearsal)
        return []
    if not exp.m.get("rehearsal"):
        return ["the manifest has no [rehearsal] table (a frozen experiment is rehearsed)"]
    try:
        code = code_pin()
        plan = exp_ledger.plan_sha256(exp.plan_rows())
    except ExperimentError as e:
        return ["cannot compute what the rehearsal must match: %s" % e]
    rec = _read(os.path.join(mdir, RECORD_NAME), RECORD_NAME, out)
    if rec:
        try:
            out += _check_record(exp, rec, code, plan)
        except ExperimentError as e:
            out.append(str(e))
        except (AttributeError, TypeError, KeyError, ValueError, IndexError) as e:
            out.append("%s is malformed (%s: %s)" % (RECORD_NAME, type(e).__name__, e))
    pl = _read(os.path.join(mdir, PLUMBING_NAME), PLUMBING_NAME, out)
    if pl:
        try:
            if pl.get("code") != code:
                out.append("the plumbing record was made for different code files than the current ones")
            if pl.get("passed") is not True or not isinstance(pl.get("records_sha256"), str) or len(pl["records_sha256"]) != 64:
                out.append("the plumbing record does not say passed with the records_sha256 of a sealed experiment")
        except (AttributeError, TypeError) as e:
            out.append("%s is malformed (%s)" % (PLUMBING_NAME, e))
    return out


# ---------- the plumbing record ----------
def plan_shape(exp):
    """What the plumbing run must have exercised: per arm (ids must agree: the evidence is of this plan), its chains, writers per chain, readers, step budget, whether it
    reads another arm's notebooks, its note method and probe, every run setting (the arm's, else the manifest's) and who plays it (the resolved player)."""
    import experiment   # the loader imports this module, so it is imported here
    m = exp.m
    return sorted([a["id"], a["chains"], a["writers_per_chain"], a["readers"], a.get("step_budget", m.get("step_budget")), "notebooks_from" in a, a.get("note_method"), a.get("probe")]
                  + [a.get(k, m.get(k)) for k in experiment.RUN_SETTINGS] + [experiment.player_of(exp, a["id"])[k] for k in ("connector", "model", "provider", "base_url", "allow_paid", "wall_secs")]
                  for a in m["arm"])


def write_plumbing(exp, workspace, run_manifest, loader):
    """Record that the plumbing case passed, from evidence only. `workspace` (the plumbing run's scratch workspace) must hold the experiment of
    `run_manifest` SEALED, with this manifest's plan shape, `verify` saying `complete` against the real run store (`$PLAYTRACE_BIN`, else the experiment's pinned binary), and a freeze record
    whose stage_c pins are the current files (so it ran under the current code pin). The record carries that experiment's records_sha256.
    `loader(manifest, workspace)` is `experiment.load`."""
    ran = loader(run_manifest, Path(workspace))
    try:
        if not ran.m.get("plumbing"):
            raise ExperimentError("the plumbing evidence %s is not a plumbing manifest (plumbing = true): only the twin made for this run counts, a real or exploratory run does not" % ran.id)
        recorded = exp_ledger.gate_state(ran)[2]
        if recorded is None or recorded != exp_ledger.freeze_sha(ran):
            raise ExperimentError("the plumbing evidence %s was not run under the freeze record beside its manifest (recorded freeze_sha %s)" % (ran.id, recorded))
        if plan_shape(ran) != plan_shape(exp):
            raise ExperimentError("the plumbing run's plan shape %s is not this manifest's %s" % (plan_shape(ran), plan_shape(exp)))
        state = exp_ledger.sealed_state(ran)   # refuses an unsealed experiment and a changed record
        v = exp_verify.verify(ran, state, exp_runstore.resolve_bin(ran))
        if not v.complete:
            raise ExperimentError("the plumbing experiment's verify says %s, not complete" % v.verdict)
        frozen, _ = exp_gates.read_freeze(ran)
        now = {p: exp_gates._sha(os.path.join(exp_gates.REPO_ROOT, p)) for p in exp_gates._walk("scripts/stage_c")}
        was = {p["path"]: p["sha256"] for p in frozen["pins"].values() if p["root"] == "repo" and p["path"].startswith("scripts/stage_c/")}
        if was != now:
            raise ExperimentError("the plumbing experiment was frozen under different stage_c files than the current ones")
    finally:
        ran.close()
    data = exp_ledger.canon({"format": FORMAT, "passed": True, "code": code_pin(), "records_sha256": state[1], "run_experiment": ran.id}).encode("utf-8")
    exp_export.atomic_write(os.path.dirname(exp.manifest_path), PLUMBING_NAME, data)
    return hashlib.sha256(data).hexdigest()
