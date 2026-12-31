"""G3: `finish` (verify, seal when the verdict allows it, write status.json) and `unseal` (design D6, gates section 8; stdlib only).
`status.json` is advisory: written whole from one read of the record, never read by a gate, never a record. The seal decision uses
the verdict from the same read, and `seal` refuses if the record changed since it was verified.
The database is read once, by `snapshot_state`; `verify` makes no database read of its own. One input is a file and not part of that read:
`rejected.jsonl` (rows the relay could not insert), read by `verify` and by the status's `rejected` count at slightly different moments.
A line that appears in between is caught by `seal` (it refuses while the file has a line), so it can only turn a seal into verify_failed."""
import json

import exp_export, exp_ledger, exp_runstore, exp_verify
from exp_db import ExperimentError

SEALABLE = ("complete", "stopped_at_cap")   # the verdicts that seal
NOT_SEALED_EXIT = 7                         # `experiment.py finish` exits 7 for any other outcome (relay.sh turns its own exit 0 into 7)


def short_chains(rows):
    """Replacement chains (chain_try 2) that ended with fewer than two notes, as "<arm> c<chain>". Replaces `too_little.txt`."""
    notes = {}
    for r in rows:
        if r.get("role") == "writer" and r.get("chain_try") == 2:
            k = (str(r.get("arm")), r.get("chain"))
            notes[k] = notes.get(k, 0) + (r.get("notes_written") or 0)
    return ["%s c%s" % k for k, n in sorted(notes.items(), key=str) if n < 2]


def status_object(exp, rows, events, exp_row, v, state, note=None):
    """The status.json object, from one read of the record (rows, events, experiment row) and the verdict computed on it."""
    sealed = bool(events) and events[-1]["event"] == "seal"
    counts = {arm: {**{role: c["kept"] for role, c in roles.items()}, "excluded": sum(sum(c["excluded"].values()) for c in roles.values())}
              for arm, roles in v.counts.items()}
    rejected, _ = exp_ledger.read_rejected(exp)
    return {"schema": 1, "experiment": exp.id, "written_at": exp_ledger.now(), "state": state,
            "verify": {"passed": not v.blocking, "verdict": v.verdict, "counts": counts,
                       "failures": [{"check": f.check, "idx": f.idx, "severity": f.severity, "message": f.message} for f in v.findings]},
            "rows": len(rows), "planned": len(exp.plan_rows()), "rejected": len(rejected),
            "spend_usd": v.spend, "cap_usd": exp.m["cap_usd"],
            "short_chains": short_chains(rows), "note": note,
            "sealed": sealed, "records_sha256": events[-1]["records_sha256"] if sealed else None, "ledger_sha256": None, "freeze_sha": exp_row["freeze_sha"],
            "seal_events": [{k: e[k] for k in ("n", "event", "at", "records_sha256", "reason")} for e in events]}


def write_status(exp, obj):
    data = (json.dumps(obj, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    return exp_export.atomic_write(exp.dir, "status.json", data)


def finish(exp, bin=None, timeout=60, seal=True):
    """Verify the record as it is, seal it when the verdict is `complete` or `stopped_at_cap` and it is not sealed yet, and write status.json.
    Returns the status object; its `state` is complete, stopped_at_cap, verify_failed or incomplete. Sealing again is a no-op (idempotent).
    seal=False (`finish --no-seal`, a relay that crashed) verifies and writes status.json but never seals; the `note` says so.
    Raises ExperimentError when there is no experiment to read (not started, no workspace)."""
    bin = bin or exp_runstore.resolve_bin(exp)
    rows, sha, events, exp_row = exp_ledger.snapshot_state(exp)
    v = exp_verify.verify(exp, (rows, sha, events, exp_row), bin, timeout)
    state = v.verdict if v.verdict in SEALABLE else ("verify_failed" if v.blocking else "incomplete")
    note = None
    if state in SEALABLE and not seal and not (events and events[-1]["event"] == "seal"):
        note = "sealing skipped: finish --no-seal (the relay exited with a crash status); verify says %s" % v.verdict
    elif state in SEALABLE and not (events and events[-1]["event"] == "seal"):
        try:
            exp_ledger.seal(exp, sha)
        except ExperimentError as e:   # a rejected row appeared, or the record moved since it was verified: fail closed
            v.findings.append(exp_verify.Finding("seal", str(e)))
            state = "verify_failed"
        else:
            rows, sha2, events, exp_row = exp_ledger.snapshot_state(exp)
            if sha2 != sha:
                raise ExperimentError("experiment %s: the sealed record's sha %s is not the verified %s" % (exp.id, sha2, sha))
    obj = status_object(exp, rows, events, exp_row, v, state, note)
    write_status(exp, obj)
    return obj


def unseal(exp, reason, bin=None, timeout=60):
    """Append an `unseal` event, then rewrite status.json (state `incomplete`, sealed false). Returns the status object."""
    exp_ledger.unseal(exp, reason)
    rows, sha, events, exp_row = exp_ledger.snapshot_state(exp)
    v = exp_verify.verify(exp, (rows, sha, events, exp_row), bin or exp_runstore.resolve_bin(exp), timeout)
    note = "unsealed (%s); verify currently says %s, so state is incomplete until finish seals again" % (reason.strip(), v.verdict)
    obj = status_object(exp, rows, events, exp_row, v, "incomplete", note)
    write_status(exp, obj)
    return obj
