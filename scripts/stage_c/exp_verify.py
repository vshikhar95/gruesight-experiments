"""verify and excluded (gates section 8, design D3/D4/C6, section 11). A gate: it fails closed. Whatever it cannot establish is a finding.
Reads only what it is given (the state of one `exp_ledger.snapshot_state` call: rows, sha, seal events, the experiment row), the plan, rejected.jsonl (a file) and
the run-counts subprocess, freeze.json (beside the manifest) and the `post` tests (a pytest subprocess that is handed the rows on stdin). It makes no
database read of its own and never opens run tables.
Early endings (controller ruling): a KEPT run that ended without spending its budget (turn cap, closed by the harness, quit, adapter failure) is a BLOCKING `ending` finding, so the seal
waits for it. A pre-registration that excludes such runs lists `ended_early` in the manifest's `exclude`: they are then excluded from the analysis and reported as FLAGS. (Design section 11
says `verify` "flags" them; blocking by default with this opt-in exclusion is the fail-closed reading.)
usage of the subprocess: <bin> run-counts RUN_ID --json  (prints one JSON object, exits non-zero for an open or unknown run)."""
import json, os
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import cycle_status, exp_gates, exp_ledger
from exp_db import ExperimentError
from exp_runstore import COUNT_KEYS, notebook_holds, run_counts   # the subprocess helpers

FULL_ENDS = ("goal_reached", "lost", "tick_budget", "step_budget")   # the game or a limit ended the run; any other reason means the player or the harness stopped before that
OPTIONAL_RULES = ("leak", "zero_act", "ended_early")   # manifest key `exclude` lists these; the default is leak and zero_act. `invalid` always applies.
DEFAULT_RULES = ("leak", "zero_act")
EXPECTED_TYPES = exp_ledger.FIELDS   # gates section 8's dict of expected types: the one object, not a copy
BLOCKING, FLAG = "blocking", "flag"


@dataclass
class Finding:
    check: str
    message: str
    idx: int | None = None
    severity: str = BLOCKING          # a `flag` is reported but does not stop a `complete`


@dataclass
class Verdict:
    verdict: str                      # complete | stopped_at_cap | incomplete
    counts: dict                      # arm -> role -> {planned, present, kept, excluded: {rule: n}}; a post test may require a minimum of `kept`
    findings: list = field(default_factory=list)
    missing: list = field(default_factory=list)   # plan idx with no original row
    spend: float = 0.0

    @property
    def complete(self):
        return self.verdict == "complete"

    @property
    def blocking(self):
        return [f for f in self.findings if f.severity == BLOCKING]

    def to_dict(self):
        return {"verdict": self.verdict, "counts": self.counts, "missing": self.missing, "spend": self.spend,
                "findings": [{"check": f.check, "idx": f.idx, "severity": f.severity, "message": f.message} for f in self.findings]}


def model_ok(want, model, connector="claude-cli"):
    """Whether the model a row records (the child's result: one model, or several joined by commas) is the one wanted: each must match by `cycle_status.model_matches`, the relay's own rule
    (`relay_lib modelcheck`): a substring for claude-cli, normalised equality for the other connectors."""
    return isinstance(model, str) and bool(model) and all(cycle_status.model_matches(want, x, connector) for x in model.split(","))


def excluded(row, manifest, replaced=frozenset()):
    """Why a ledger row is left out of the analysis, or None. Pure: the row, the validated manifest and the set of idx a VALID replacement replaces (`replaced_idx`) in, a rule name out.
    `invalid` (status is not ok) and `replaced` (a valid replacement names the row) always apply; the manifest's `exclude` picks among the optional rules."""
    rules = manifest.get("exclude", DEFAULT_RULES)
    if row.get("status") != "ok":
        return "invalid"
    if row.get("idx") in replaced:
        return "replaced"
    if "leak" in rules and row.get("leak_hits"):
        return "leak"
    if "zero_act" in rules and row.get("role") == "reader" and not row.get("steps"):
        return "zero_act"
    if "ended_early" in rules and row.get("end_reason") not in FULL_ENDS:
        return "ended_early"
    return None


def _replacements(rows, plan, by_idx):
    """The one definition of a valid replacement. Returns (the idx of the rows a VALID replacement (idx above the plan, passing every check here) replaces; every problem as
    the list of findings `(check, message, idx)`. Which rows may be replaced: a failed row (status not ok, or `note_ok` false) by a row of the same arm, chain, seq and try, or a first-try row of a
    chain whose first-try writers wrote fewer than 2 notes by a try-2 row (a chain's second try stands in for the first try's writer at that seq). A planned row replaces nothing;
    a replacement leads back along `replaces` to a planned row with the same config and budget; a row is replaced at most once."""
    n_plan = len(plan)
    plan_by = {p["idx"]: p for p in plan}
    replaced, found = set(), []

    def add(check, msg, idx=None):
        found.append((check, msg, idx))
    notes = Counter()   # first-try notes per (arm, chain): a try-2 row may replace a first-try row only when these total fewer than 2
    for r in rows:
        if r.get("role") == "writer" and (r.get("chain_try") or 1) == 1:
            notes[(r.get("arm"), r.get("chain"))] += r.get("notes_written") or 0
    repl = Counter()
    for r in rows:
        i = r.get("idx")
        if isinstance(i, int) and i <= n_plan and r.get("replaces") is not None:
            add("replacement", "a planned row (idx %s) cannot replace anything" % i, i)
        if not isinstance(i, int) or i <= n_plan:
            continue
        n0 = len(found)
        t = by_idx.get(r.get("replaces"))
        if r.get("replaces") is None or t is None:
            add("replacement", "idx %s has no `replaces` naming an existing row" % i, i)
            continue
        repl[r["replaces"]] += 1
        site = all(t.get(k) == r.get(k) for k in ("arm", "chain", "seq"))
        tt, rt = t.get("chain_try") or 1, r.get("chain_try") or 1
        failed = t.get("status") != "ok" or t.get("note_ok") is False   # D11: the rule that replaces a failed writer run keys on `note_ok` (and a run that is not ok)
        retry = tt == 1 and rt == 2 and notes[(t.get("arm"), t.get("chain"))] < 2   # the `chain_try` check below says the same from the try-2 row's side
        if r.get("role") != "writer" or t.get("role") != "writer" or not site or not ((tt == rt and failed) or retry):
            add("replacement", "idx %s does not replace a failed writer run of the same arm, chain, seq and try (or a first-try writer of a chain with fewer than 2 notes, for a second try)" % i, i)
        o, seen = t, {i}
        while o is not None and o.get("idx") not in plan_by and o.get("idx") not in seen:   # back along `replaces` to the planned row
            seen.add(o.get("idx"))
            o = by_idx.get(o.get("replaces"))
        if o is None or o.get("idx") not in plan_by:
            add("replacement", "idx %s does not lead back to a planned row" % i, i)
        else:
            for k in ("config_sha256", "step_budget"):
                if r.get(k) != plan_by[o["idx"]].get(k):
                    add("plan", "%s is %r, the planned row %s says %r" % (k, r.get(k), o["idx"], plan_by[o["idx"]].get(k)), i)
        if len(found) == n0:
            replaced.add(r["replaces"])
    for k, n in repl.items():
        if n > 1:
            add("replacement", "row %s is replaced %d times" % (k, n), k)
    return replaced, found


def replaced_idx(exp, rows):
    """The idx of the rows a valid replacement replaces (what `excluded` takes as `replaced`): the analysis's way to the same exclusion `verify` applies. The findings are `verify`'s."""
    return _replacements(rows, exp.plan_rows(), {r.get("idx"): r for r in rows})[0]


def _rejected(exp):
    """(lines, cost in them, problem): exp_ledger.read_rejected's answer, counted. An unreadable line counts as a line and as no cost."""
    rej, problem = exp_ledger.read_rejected(exp)
    if problem:
        return 0, 0.0, problem
    return len(rej), sum(r[k] for r in rej if r for k in exp_ledger.COSTS if type(r.get(k)) in (int, float)), None


def verify(exp, state, bin, timeout=60):
    """The verdict, always against the real run store (`<bin> run-counts`). See `_verify`."""
    return _verify(exp, state, bin, timeout, lambda b, run_id, t: run_counts(b, run_id, workspace=exp.workspace, timeout=t),
                   lambda nb, n, sha: notebook_holds(bin, os.path.join(str(exp.dir), "notebooks", nb), n, sha, workspace=exp.workspace, timeout=timeout))


def _verify(exp, state, bin, timeout, counts, notebook=None):
    """Verdict for the experiment, from `state` = (rows, records_sha256, seal events, experiments row) of one `snapshot_state` call. `bin`: the gruesight binary that serves run-counts
    (each call gets `timeout` seconds). `counts` is the run-counts call; the public `verify` passes the real one. Only exp_rehearsal imports this form (its simulated rows carry their own counts; a test greps the call sites). `notebook`
    (name, entries, sha) says why the database does not hold the notebook a writer started with, or None when it does. `complete` needs no blocking finding and no missing planned row."""
    rows, sha, events, exp_row = state
    m = exp.m
    F = []

    def add(check, msg, idx=None, sev=BLOCKING):
        F.append(Finding(check, msg, idx, sev))
    plan = exp.plan_rows()
    by_idx = {}
    for r in rows:
        i = r.get("idx")
        if i in by_idx:
            add("plan", "two ledger rows have idx %s" % i, i)
        by_idx[i] = r

    for r in rows:   # types and statuses (a row the insert would refuse can only be an old one)
        try:
            exp_ledger.check_row(r)
        except ExperimentError as e:
            add("types", str(e), r.get("idx"))

    if exp_row.get("plan_sha256") != exp_ledger.plan_sha256(plan):
        add("plan", "the plan rebuilt from the manifest is not the plan the experiment started with")

    # original rows against their plan rows
    n_plan = len(plan)
    plan_by = {p["idx"]: p for p in plan}
    for p in plan:
        r = by_idx.get(p["idx"])
        if r is None:
            continue
        for k in ("arm", "role", "chain", "seq", "config_sha256", "nb_src", "step_budget"):
            if r.get(k) != p.get(k):
                add("plan", "%s is %r, the plan says %r" % (k, r.get(k), p.get(k)), p["idx"])
    missing = [p["idx"] for p in plan if p["idx"] not in by_idx]

    replaced, found = _replacements(rows, plan, by_idx)
    for f in found:
        add(*f)
    why = {id(r): excluded(r, m, replaced) for r in rows}

    # try-2 writers need a try-1 notebook with fewer than two notes
    notes = Counter()
    for r in rows:
        if r.get("role") == "writer" and (r.get("chain_try") or 1) == 1:
            notes[(r.get("arm"), r.get("chain"))] += r.get("notes_written") or 0
    for r in rows:
        if r.get("role") == "writer" and r.get("chain_try") == 2 and notes[(r.get("arm"), r.get("chain"))] >= 2:
            add("chain_try", "a try-2 writer for a chain whose try-1 notebook has %d notes" % notes[(r.get("arm"), r.get("chain"))], r.get("idx"))

    # the notes a writer started from are still in the database, also after its chain started again (schema 2: before it, notes were only files)
    for r in rows if notebook and exp_row["schema_version"] >= 2 else ():
        nb = r.get("nb_read")
        if r.get("role") == "writer" and nb:
            problem = notebook(nb["name"], nb["entries"], nb["sha256"])
            if problem:
                add("notebook", "the notes this writer started with are not in the database: %s" % problem, r.get("idx"))

    import experiment   # the loader imports this module
    has = experiment.has_player(m)
    # pins: one value, and the manifest's own
    for k in ("manifest_sha256", "binary_sha256", "launcher_sha256"):
        vals = {r.get(k) for r in rows}
        if len(vals) > 1:
            add("pins", "%s has %d values: %s" % (k, len(vals), sorted(map(str, vals))))
    for r in rows:
        if r.get("manifest_sha256") != exp.manifest_sha256:
            add("pins", "manifest_sha256 is not this manifest's", r.get("idx"))
        want = r.get("player_model")   # what the harness asked this row's arm to play (experiment.player_of); a legacy row of a manifest with no player table has none: guards.model
        if has and r.get("status") == "ok" and not want:
            add("pins", "a row of a manifest with a player table has no player_model", r.get("idx"))
        want = want or m["guards"]["model"]
        if r.get("status") == "ok" and not model_ok(want, r.get("model"), r.get("connector") or "claude-cli"):   # `model` is the model(s) the child's result says the run's PLAYER used, for every role (relay_lib `row`); the writer guard (writer_model) is checked on note_model/note_cost by the note method. A row that is not ok is invalid and excluded already
            add("pins", "model is %r, the manifest's guard says %r (every model that ran must match it)" % (r.get("model"), want), r.get("idx"))
        if r.get("leak_hits") and r.get("status") == "ok":
            add("leak", "a leak row not marked INVALID", r.get("idx"))

    # a plumbing manifest's rows say so, and no other experiment's row does (exp_row stamps it from the manifest)
    for r in rows:
        if bool(m.get("plumbing")) != (r.get("plumbing") is True):
            add("plumbing", "a row %s marked plumbing" % ("of a plumbing experiment is not" if m.get("plumbing") else "of an experiment that is not a plumbing run is"), r.get("idx"))

    # the relay always records the hash of the prompt it sent: a row of a real experiment (not exploratory, not plumbing) with a run and no hash is a hand-built one
    if not m.get("exploratory") and not m.get("plumbing"):
        for r in rows:
            if r.get("run_id") and not r.get("prompt_sha256"):
                add("prompt", "a row with a run id has no prompt_sha256 (the relay always records it)", r.get("idx"))

    # the freeze (G1): the record the experiment started under, the plan it froze, the `post` tests. An exploratory experiment has none: its rows say so.
    if m.get("exploratory"):
        for r in rows:
            if r.get("exploratory") is not True:
                add("freeze", "a row of an exploratory experiment is not marked exploratory", r.get("idx"))
    else:
        try:
            rec, fsha = exp_gates.read_freeze(exp)
        except ExperimentError as e:
            add("freeze", str(e))
        else:
            if exp_row.get("freeze_sha") != fsha:
                add("freeze", "the freeze record is %s, the experiment started under %s" % (fsha, exp_row.get("freeze_sha")))
            if rec["plan_sha256"] != exp_ledger.plan_sha256(plan):
                add("freeze", "the plan rebuilt now is not the plan the freeze pinned")
            for r in rows:
                if r.get("freeze_sha") != exp_row.get("freeze_sha"):
                    add("freeze", "freeze_sha is %r, the experiment's is %r" % (r.get("freeze_sha"), exp_row.get("freeze_sha")), r.get("idx"))
                if r.get("exploratory"):
                    add("freeze", "a row of a frozen experiment is marked exploratory", r.get("idx"))
            try:
                bad = exp_gates.run_phase(exp, "post", rows)
            except ExperimentError as e:
                bad = str(e)
            if bad:
                add("post", bad)

    # runs. Only a row excluded as invalid may skip them (a failed run need not have a run); every other row needs its run.
    checked = [r for r in rows if why[id(r)] != "invalid" or r.get("run_id")]
    for r in checked:
        i = r.get("idx")
        soft = FLAG if (why[id(r)] or i in replaced) else BLOCKING   # an excluded or replaced row's ending and budget are reported, not blocking
        if r.get("end_reason") not in FULL_ENDS:
            add("ending", "the run ended with %r, not by its goal, its loss or a limit" % r.get("end_reason"), i, soft)
        b = r.get("step_budget")
        steps = r.get("steps")
        if b is not None and (steps != b if r.get("end_reason") not in FULL_ENDS[:3] else not (isinstance(steps, int) and 0 < steps <= b)):   # the goal, a loss or the ticks may end a run sooner
            add("budget", "%r steps against a budget of %d" % (r.get("steps"), b), i, soft)
        if not r.get("run_id"):
            add("counts", "no run_id, so the counts cannot be checked", i)
            continue
        try:
            c = counts(bin, r["run_id"], timeout)
        except ExperimentError as e:
            add("counts", str(e), i)
            continue
        for k in COUNT_KEYS:
            if k == "turns_sha256" and r.get(k) is None and exp_row["schema_version"] == 1:
                continue   # a row from before turns were stored; every later row carries the field
            if r.get(k) != c[k]:
                add("counts", "%s is %r in the ledger, the run store says %r" % (k, r.get(k), c[k]), i)
    for r in rows:
        if why[id(r)] == "ended_early":
            add("ending", "excluded as ended_early", r.get("idx"), FLAG)

    # uniformity (kept rows: the ones the analysis uses). An experiment pins ONE transport and one step grain (design section 11): they must be the same across the whole experiment,
    # whatever the arm or role. The surface is per arm AND role: an arm's writers and readers have their own tools, so their own surface.
    # Transport and step grain are compared over EVERY row that has a run id (an excluded or replaced row too: a session played on another transport must not hide behind an
    # exclusion); the surface and the prompt are compared over the kept rows of each arm and role.
    kept = [r for r in rows if not why[id(r)]]
    for k in ("step_grain", "transport"):
        vals = {r.get(k) for r in rows if r.get("run_id")}
        if len(vals) > 1:
            add("uniformity", "the experiment mixes %s: %s" % (k, sorted(map(str, vals))))
    for arm in sorted({r.get("arm") for r in kept}, key=str):   # who played: one connector, provider and model per arm (its writers and readers alike)
        for k in ("connector", "provider", "player_model"):
            vals = {r.get(k) for r in kept if r.get("arm") == arm}
            if len(vals) > 1:
                add("uniformity", "arm %s mixes %s: %s" % (arm, k, sorted(map(str, vals))))
    for arm, role in sorted({(r.get("arm"), r.get("role")) for r in kept}, key=str):
        for k in ("surface_sha256", "prompt_sha256"):
            vals = {r.get(k) for r in kept if r.get("arm") == arm and r.get("role") == role}
            if len(vals) > 1:
                add("uniformity", "arm %s (%s runs) mixes %s: %s" % (arm, role, k, sorted(map(str, vals))))

    # rejected rows: a run whose row was lost
    nrej, rej_cost, problem = _rejected(exp)
    if problem:
        add("rejected", problem)
    if nrej:
        add("rejected", "%d line(s) in rejected.jsonl: a run whose row was lost" % nrej)

    # a sealed experiment's snapshot is the seal's
    if events and events[-1]["event"] == "seal" and events[-1]["records_sha256"] != sha:
        add("seal", "the snapshot's sha %s is not the seal's %s" % (sha, events[-1]["records_sha256"]))

    # counts per arm and role, spend, verdict
    counts = defaultdict(lambda: defaultdict(lambda: {"planned": 0, "present": 0, "kept": 0, "excluded": {}}))
    for p in plan:
        counts[str(p["arm"])][str(p["role"])]["planned"] += 1
    for r in rows:
        c = counts[str(r.get("arm"))][str(r.get("role"))]
        c["present"] += 1
        if why[id(r)]:
            c["excluded"][why[id(r)]] = c["excluded"].get(why[id(r)], 0) + 1
        else:
            c["kept"] += 1
    spend = round(sum(r[k] for r in rows for k in exp_ledger.COSTS if type(r.get(k)) in (int, float)) + rej_cost, 9)
    if any(f.severity == BLOCKING for f in F):
        word = "incomplete"
    elif not missing:
        word = "complete"
    else:
        word = "stopped_at_cap" if spend >= m["cap_usd"] * m.get("stop_at", 0.8) else "incomplete"
    return Verdict(word, {a: {ro: c for ro, c in d.items()} for a, d in counts.items()}, F, missing, spend)
