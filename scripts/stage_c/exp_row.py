"""Build one ledger row from typed values and insert it (design D3, D4, D5; `experiment.py row`).
The caller says what only it knows (which plan row, the run id, status, costs, models, wall times, pins, the notebook it read, note and probe
fields). The layer fills in what it can derive: the plan fields from `build(exp)` by idx, the counts from `run-counts`. A caller-supplied
value for a derived field is refused, and so is a value of the wrong type (a cost as a string). A refusal is appended to rejected.jsonl,
like a refused insert: the run happened, so its lost row blocks the seal and its cost is counted."""
import os, tomllib

import exp_ledger, exp_runstore
from exp_db import ExperimentError

PLAN_FIELDS = ("arm", "role", "chain", "seq", "checkpoint", "step_budget", "nb_src", "config_sha256", "manifest_sha256")   # from the plan row
COUNT_FIELDS = exp_runstore.COUNT_KEYS                                                                                     # from run-counts
PLAYER_FIELDS = ("connector", "provider", "player_model", "cost_basis", "preset")   # from the manifest's resolved player (experiment.player_of) and the arm config
SETTING_FIELDS = ("budget_shown", "claims_told", "note_limit", "turn_cap", "step_deadline_secs", "rebuild_secs", "continue_until_budget", "max_resumes", "told_placement", "why", "history_steps",
                  "goal", "goal_text", "lose", "tick_budget")   # the run's effective settings: the first four from run-counts (when the binary prints them), the rest from the plan
DEFAULT_STEP_DEADLINE_SECS, DEFAULT_REBUILD_SECS = 300, 600   # src/settings.rs: not on the run row, so the plan's value or these (test_cross_language_constants)
DERIVED = PLAN_FIELDS + COUNT_FIELDS + PLAYER_FIELDS + SETTING_FIELDS + ("freeze_sha", "exploratory", "plumbing")   # the last three come from the experiment: the freeze record and the manifest
CALLER = {k: v for k, v in exp_ledger.FIELDS.items() if k not in DERIVED}   # name -> kind
CALLER["cost_reported"] = exp_ledger._B   # not stored: every request of a token-capped openai-chat session reported its cost, so its `cost_basis` is `reported`
CALLER["plan_idx"] = "int"   # the plan row this run plays; `idx` (default: the same) is its ledger row number, which differs for a second try or a replacement


def build_row(exp, given, bin):
    """The full ledger row for `given`, not yet inserted. Raises ExperimentError."""
    if not isinstance(given, dict):
        raise ExperimentError("a row must be a JSON object")
    for k in given:
        if k in DERIVED:
            raise ExperimentError("%r is derived (from the plan or the run store); the caller does not supply it" % k)
        if k not in CALLER:
            raise ExperimentError("unknown row field %r" % k)
    for k, v in given.items():
        if v is not None and not exp_ledger._kind_ok(CALLER[k], v):
            raise ExperimentError("row field %r must be %s, got %s %r" % (k, CALLER[k], type(v).__name__, v))
    if type(given.get("cost")) not in (int, float):
        raise ExperimentError("cost is required as a number on every row (0 if nothing was spent): a row without one cannot be fixed later, "
                              "and the dollar ceiling cannot be totalled with it")
    pi = given.get("plan_idx")
    if pi is None or given.get("status") is None:
        raise ExperimentError("plan_idx and status are required")
    plan = {p["idx"]: p for p in exp.plan_rows()}
    if pi not in plan:
        raise ExperimentError("plan_idx %r is not a plan row (the plan has %d)" % (pi, len(plan)))
    row = {k: v for k, v in given.items() if k != "plan_idx"}
    row["idx"] = given.get("idx") if given.get("idx") is not None else pi
    row.update({k: plan[pi][k] for k in PLAN_FIELDS if plan[pi].get(k) is not None})
    import experiment   # the loader imports this module
    p = experiment.player_of(exp, plan[pi]["arm"])
    complete = row.pop("cost_reported", False)
    basis = "reported" if complete and p["cost_basis"] == "unreported" else p["cost_basis"]
    row.update(connector=p["connector"], provider=p["provider"], player_model=p["model"], cost_basis=basis)
    try:   # the preset the run's config names (the plan row's `config`, relative to the manifest)
        with open(os.path.join(os.path.dirname(exp.manifest_path), plan[pi]["config"]), "rb") as f:
            preset = tomllib.load(f).get("preset")
    except (OSError, tomllib.TOMLDecodeError):
        preset = None
    if isinstance(preset, str):
        row["preset"] = preset
    row["step_deadline_secs"] = plan[pi].get("step_deadline_secs", DEFAULT_STEP_DEADLINE_SECS)
    row["rebuild_secs"] = plan[pi].get("rebuild_secs", DEFAULT_REBUILD_SECS)
    row.update({k: plan[pi][k] for k in ("continue_until_budget", "max_resumes", "told_placement", "why", "history_steps", "goal", "goal_text", "lose", "tick_budget") if k in plan[pi]})   # from the plan only when the manifest sets them (the binary's defaults are not stamped)
    if exp.m.get("plumbing"):
        row["plumbing"] = True   # every row of a `plumbing = true` manifest says so (its numbers are never a result); a caller cannot change it. The manifest's sha is pinned, so the flag cannot be flipped after `start`
    if exp.m.get("exploratory"):
        row["exploratory"] = True   # every row of an exploratory experiment says so; a caller cannot change it
    else:
        row["freeze_sha"] = exp_ledger.freeze_sha(exp)
    if row.get("run_id") is not None:
        c = exp_runstore.run_counts(bin, row["run_id"], workspace=exp.workspace)
        row.update({k: c[k] for k in COUNT_FIELDS})
        row.update({k: c[k] for k in exp_runstore.OPTIONAL_COUNT_KEYS if c.get(k) is not None})   # the run row's effective settings, when the pinned binary prints them (a fork's [store] is laid over its parent's)
        # the two sources must agree on an adapter failure: the row's status comes from the exported trace (cycle_status), the end reason from the store. A row that is `ok` for a run
        # the store says ended `adapter_failed` (or `INVALID_adapter` for a run it says did not) means the exported trace was unreadable or wrong: refused, not recorded.
        if (row["status"] == "ok" and c["end_reason"] == "adapter_failed") or (row["status"] == "INVALID_adapter" and c["end_reason"] != "adapter_failed"):
            raise ExperimentError("the row's status %s disagrees with the run store, which says the run ended %s: the exported trace was unreadable or the run store changed" % (row["status"], c["end_reason"]))
    elif row["status"] == "ok":
        raise ExperimentError("a row with status ok needs a run_id (only a run that failed to start has none)")
    return row


def add_row(exp, given, bin):
    """Build and insert. Returns the inserted row. Any refusal is recorded in rejected.jsonl (when `given` is an object) and raised."""
    try:
        row = build_row(exp, given, bin)
    except ExperimentError as e:
        if isinstance(given, dict):
            exp_ledger.reject(exp, given, e)
        raise
    exp_ledger.insert_row(exp, row)   # records its own refusals
    return row
