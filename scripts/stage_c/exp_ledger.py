"""The experiment ledger: ledger rows, the canonical export bytes, snapshots, seals (design D5, D6; stdlib only).
Owns the tables `experiments`, `experiment_runs` and `seal_events` and touches no other (D16: tests enforce it with an authorizer).
Python checks every refusal first and says why; the schema's triggers and CHECKs are the backstop.
An `exp` here is anything with `.id`, `.dir`, `.manifest_sha256`, `.manifest_path`, `.conn`, `.read_conn` and `.plan_rows()` (experiment.Exp)."""
import contextlib, fcntl, hashlib, json, os, sqlite3, stat, subprocess, time
from datetime import datetime, timezone

import exp_db
from exp_db import ExperimentError, with_write

EXPORT_FORMAT = 1
INT64 = (-2**63, 2**63 - 1)

# Ledger row fields (design section 4, minus measures, nb_pre_seq and nb_post_seq, plus transport and exploratory).
# name -> kind; required fields refuse absent and null, the rest allow both. The three costs are the only costs.
_I, _N, _S, _B, _L, _D = "int", "number", "str", "bool", "list", "dict"
REQUIRED = {"idx": _I, "arm": _S, "role": _S, "status": _S}
OPTIONAL = {
    "chain": _I, "seq": _I, "chain_try": _I, "replaces": _I, "checkpoint": _S, "step_budget": _I, "nb_src": _S,
    "run_id": _S, "run_sha256": _S, "turns_sha256": _S, "freeze_sha": _S, "manifest_sha256": _S, "config_sha256": _S, "binary_sha256": _S,
    "launcher_sha256": _S, "surface_sha256": _S, "prompt_sha256": _S,   # prompt_sha256: the sha of the exact prompt text sent to the player (relay.sh hashes the string it passes to the child)
    "steps": _I, "ticks": _I, "deaths": _I, "episodes": _L, "first_death_step": _I, "end_reason": _S, "step_grain": _S,
    "nb_read": _D,
    "note_method": _S, "note_method_sha256": _S, "note_launched": _B, "note_ok": _B, "note_failure": _S, "notes_written": _I, "note_ids": _L,
    "note_out_sha256": _S, "probe_out_sha256": _S,   # sha of the after-run step's run files (note_method.py: its harness-result.json lists every file's sha)
    "probe": _S, "probe_ok": _B,
    "cost": _N, "note_cost": _N, "probe_cost": _N,
    "leak_hits": _I, "model": _S, "note_model": _S, "wall_start": _S, "wall_end": _S,
    # who played and under which settings (exp_row.PLAYER_FIELDS, SETTING_FIELDS and relay_lib.CHILD_FIELDS name them; test_player_choice diffs the lists). `provider` is who served the model
    # (anthropic, openai, openrouter, local), `connector` the launcher; cost_basis is reported, local or subscription (a subscription's 0 USD is not money spent).
    "data_policy": _D,   # only in rows written until 2026-12-29
    "connector": _S, "provider": _S, "player_model": _S, "cost_basis": _S, "preset": _S, "tokens_in": _I, "tokens_out": _I, "run_config_sha256": _S,
    "budget_shown": _S, "claims_told": _B, "note_limit": _I, "turn_cap": _I, "step_deadline_secs": _I, "rebuild_secs": _I,
    "continue_until_budget": _B, "max_resumes": _I, "told_placement": _S, "why": _B, "history_steps": _I,
    "goal": _S, "goal_text": _S, "lose": _S, "tick_budget": _I,
    "transport": _S, "exploratory": _B, "plumbing": _B,   # exploratory and plumbing are stamped by the layer from the manifest (exp_row), never passed by a caller
}
FIELDS = {**REQUIRED, **OPTIONAL}
# What the relay writes as a row's `status` (cycle_status.py status_of and row, relay_lib.py): `ok`, or one of the rest, all of which the analysis leaves out.
STATUSES = ("ok", "unknown_model", "INVALID_model", "INVALID_replay", "INVALID_ingest", "INVALID_adapter", "INVALID_leak", "INVALID_trace")
COSTS = ("cost", "note_cost", "probe_cost")


def now():
    """UTC ISO-8601, whole seconds. Callers never pass a time; tests replace this function."""
    return datetime.fromtimestamp(time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_commit(path):
    """`git rev-parse HEAD` of the repository holding `path` (a directory). Refuses when there is none: a freeze needs a commit."""
    r = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True)
    sha = r.stdout.strip()
    if r.returncode != 0 or len(sha) != 40:
        raise ExperimentError("no git commit for %s: %s" % (path, r.stderr.strip() or "not a repository"))
    return sha


def canon(obj):
    """One canonical JSON line, as a str (design D5(d), data model 6.2): sorted keys by code point, no spaces, raw UTF-8 characters,
    NaN and infinity refused, floats as Python's shortest round-trip repr (1e-07, 3.0, -0.0), then a newline."""
    try:
        s = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n"
        s.encode("utf-8")   # a lone surrogate is not text
        return s
    except (ValueError, TypeError) as e:
        raise ExperimentError("not canonical JSON: %s" % e) from e


def canonical_bytes(exp_row, rows, seal_events):
    """The bytes a seal pins: a format line, the experiment row, the ledger rows in the order given, the seal events in the order given."""
    lines = [{"table": "export", "row": {"format": EXPORT_FORMAT}}, {"table": "experiments", "row": exp_row}]
    lines += [{"table": "experiment_runs", "row": r} for r in rows]
    lines += [{"table": "seal_events", "row": e} for e in seal_events]
    return "".join(canon(x) for x in lines).encode("utf-8")


def plan_sha256(plan_rows):
    return hashlib.sha256("".join(canon(r) for r in plan_rows).encode("utf-8")).hexdigest()


def _kind_ok(kind, v):
    if kind == _I:
        return type(v) is int and INT64[0] <= v <= INT64[1]
    if kind == _N:
        return type(v) in (int, float)
    return {_S: isinstance(v, str), _B: v is True or v is False, _L: isinstance(v, list), _D: isinstance(v, dict)}[kind]


def _walk(v, where):
    """JSON data only: str keys, no tuples, ints within int64 (SQLite would read a larger one back as a float)."""
    if isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str):
                raise ExperimentError("%s: key %r is not a string" % (where, k))
            _walk(x, "%s.%s" % (where, k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            _walk(x, "%s[%d]" % (where, i))
    elif type(v) is int:
        if not INT64[0] <= v <= INT64[1]:
            raise ExperimentError("%s: integer %d does not fit 64 bits" % (where, v))
    elif v is not None and type(v) not in (str, float, bool):
        raise ExperimentError("%s: %s is not JSON data" % (where, type(v).__name__))


def check_row(row, need_idx=True):
    """Refuse a ledger row with an unknown field, a wrong type (a cost or index as a string, a bool as a number), a missing required
    field or a negative cost. The same rules are in the schema's json_type CHECKs; this says which field and why."""
    if not isinstance(row, dict):
        raise ExperimentError("a ledger row must be a JSON object")
    unknown = sorted(k for k in row if not isinstance(k, str) or k not in FIELDS)
    if unknown:
        raise ExperimentError("unknown ledger field(s): %s" % ", ".join(map(repr, unknown)))
    for k, kind in FIELDS.items():
        v = row.get(k)
        if v is None:
            if k in REQUIRED and not (k == "idx" and not need_idx):
                raise ExperimentError("ledger field %r is required" % k)
        elif not _kind_ok(kind, v):
            raise ExperimentError("ledger field %r must be %s, got %s %r" % (k, kind, type(v).__name__, v))
    if row.get("status") not in STATUSES:
        raise ExperimentError("ledger field 'status' must be one of %s, got %r" % (", ".join(STATUSES), row.get("status")))
    if row.get("idx") is not None and row["idx"] < 1:
        raise ExperimentError("idx must be >= 1")
    for k in COSTS:
        v = row.get(k)
        if v is not None and not v >= 0:   # also refuses NaN
            raise ExperimentError("%s must be a finite number >= 0, got %r" % (k, v))
    _walk(row, "row")


def _sealed(c, exp_id):
    r = c.execute("SELECT event FROM seal_events WHERE experiment=? ORDER BY n DESC LIMIT 1", (exp_id,)).fetchone()
    return bool(r) and r[0] == "seal"


def _refuse_db(e):
    return ExperimentError("the database refused it: %s" % e)


def _flush(fd):
    """Full flush to the disk (macOS F_FULLFSYNC, like the database's fullfsync), else fsync."""
    try:
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
    except (OSError, AttributeError):
        os.fsync(fd)


full_flush = _flush   # the public name for other modules (exp_export)


def _reject(exp, row, err):
    """Append the refused row to rejected.jsonl (counted in spend, blocks the seal), flush file and directory."""
    try:
        line = canon({"at": now(), "error": str(err), "row": row})
    except ExperimentError:
        line = canon({"at": now(), "error": str(err), "row_repr": repr(row)})
    d = str(exp.dir)
    os.makedirs(d, exist_ok=True)
    fd = os.open(os.path.join(d, "rejected.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
        _flush(fd)
    finally:
        os.close(fd)
    dfd = os.open(d, os.O_RDONLY)
    try:
        _flush(dfd)
    finally:
        os.close(dfd)


reject = _reject   # the public name for exp_row: a refusal before the insert is recorded the same way


def _rejected_count(exp):
    try:
        with open(os.path.join(str(exp.dir), "rejected.jsonl"), "rb") as f:
            return sum(1 for l in f if l.strip())
    except FileNotFoundError:
        return 0


FREEZE_NAME = "freeze.json"
FREEZE_FORMAT = 1


def freeze_path(exp):
    """The freeze record, beside the manifest (in git)."""
    return os.path.join(os.path.dirname(exp.manifest_path), FREEZE_NAME)


def freeze_sha(exp):
    """sha256 of the freeze record's bytes; None for an exploratory experiment (it is never frozen). A frozen experiment without a record
    is refused: the order is freeze, gate, start."""
    if exp.m.get("exploratory"):
        return None
    try:
        with open(freeze_path(exp), "rb") as f:
            data = f.read()
    except OSError as e:
        raise ExperimentError("experiment %s has no freeze record (%s): run `experiment.py freeze` first, or set exploratory = true" % (exp.id, e)) from e
    try:
        rec = json.loads(data)
    except ValueError:
        rec = None
    if not isinstance(rec, dict) or rec.get("format") != FREEZE_FORMAT or rec.get("experiment") != exp.id:
        raise ExperimentError("%s is not a format-%d freeze record of experiment %s" % (freeze_path(exp), FREEZE_FORMAT, exp.id))
    return hashlib.sha256(data).hexdigest()


def start(exp):
    """Insert the experiment's row once. Starting again with the same manifest, plan and freeze changes nothing; a different manifest_sha256,
    plan or freeze is refused, so a ledger never mixes two plans. `experiments` rows never change, so a changed freeze needs a new experiment name."""
    plan = plan_sha256(exp.plan_rows())
    freeze = freeze_sha(exp)
    with with_write(exp.conn) as c:
        cur = c.execute("SELECT manifest_sha256, plan_sha256, freeze_sha FROM experiments WHERE id=?", (exp.id,)).fetchone()
        if cur is not None:
            if cur[2] != freeze:
                raise ExperimentError("experiment %s started under freeze %s, the record now is %s: a changed freeze needs a new experiment name" % (exp.id, cur[2], freeze))
            if cur[0] != exp.manifest_sha256:
                raise ExperimentError("experiment %s was started with manifest %s, this one is %s" % (exp.id, cur[0], exp.manifest_sha256))
            if cur[1] != plan:
                raise ExperimentError("experiment %s: the plan changed since it was started (manifest the same, plan %s -> %s)" % (exp.id, cur[1], plan))
            return
        commit = git_commit(os.path.dirname(exp.manifest_path))
        try:
            c.execute("INSERT INTO experiments (id, manifest_sha256, plan_sha256, freeze_sha, git_commit, schema_version) VALUES (?,?,?,?,?,?)",
                      (exp.id, exp.manifest_sha256, plan, freeze, commit, exp_db.SCHEMA_VERSION))
        except sqlite3.DatabaseError as e:
            raise _refuse_db(e) from e


def insert_row(exp, row):
    """Insert one ledger row in one transaction and return its idx. A row without `idx` gets max(plan size, highest idx) + 1, chosen
    inside the same transaction.

    Any refused write, including one to a sealed or unstarted experiment, is appended to <exp.dir>/rejected.jsonl (flushed to disk) and
    raises ExperimentError. A failure inside the transaction is recorded before the rollback, so a concurrent seal cannot miss it.
    That line is evidence of a run whose row was lost, and it blocks the next seal until a person resolves it: re-insert the row
    (a replacement row with `replaces`) or decide it is not a run, then empty or remove the file."""
    recorded = False
    try:
        check_row(row, need_idx=False)
        plan_n = len(exp.plan_rows())
        row = dict(row)
        with with_write(exp.conn) as c:
            try:
                if c.execute("SELECT 1 FROM experiments WHERE id=?", (exp.id,)).fetchone() is None:
                    raise ExperimentError("experiment %s has not been started" % exp.id)
                if _sealed(c, exp.id):
                    raise ExperimentError("experiment %s is sealed; unseal it first" % exp.id)
                if row.get("idx") is None:
                    row["idx"] = max(plan_n, c.execute("SELECT coalesce(max(idx), 0) FROM experiment_runs WHERE experiment=?", (exp.id,)).fetchone()[0]) + 1
                if c.execute("SELECT 1 FROM experiment_runs WHERE experiment=? AND idx=?", (exp.id, row["idx"])).fetchone():
                    raise ExperimentError("experiment %s already has a ledger row with idx %d" % (exp.id, row["idx"]))
                try:
                    c.execute("INSERT INTO experiment_runs (experiment, row_json) VALUES (?,?)", (exp.id, canon(row)[:-1]))
                except sqlite3.DatabaseError as e:
                    raise _refuse_db(e) from e
            except Exception as e:   # still inside the transaction: record the line before the rollback
                err = e if isinstance(e, ExperimentError) else ExperimentError("insert failed: %s: %s" % (type(e).__name__, e))
                _reject(exp, row, err)
                recorded = True
                raise err from e
        return row["idx"]
    except Exception as e:
        if recorded:
            raise
        err = e if isinstance(e, ExperimentError) else ExperimentError("insert failed: %s: %s" % (type(e).__name__, e))
        try:
            _reject(exp, row if isinstance(row, dict) else {"not_a_row": repr(row)}, err)
        except Exception as e2:
            raise ExperimentError("%s (and rejected.jsonl could not be written: %s)" % (err, e2)) from e
        raise err from e


def _no_constant(name):
    raise ValueError("stored JSON holds %s" % name)


@contextlib.contextmanager
def _read_txn(c):
    """One read transaction (a no-op inside a transaction the caller already holds)."""
    if c.in_transaction:
        yield c
        return
    c.execute("BEGIN")
    try:
        yield c
    finally:
        c.execute("COMMIT")


EVENT_COLS = ("experiment", "n", "event", "records_sha256", "reason", "at", "last_row_no")


def _state(c, exp_id, below_n=None):
    """(experiments row, ledger rows, seal events). With below_n=k: what the seal with n=k covered, which is the ledger rows up to
    that seal's last_row_no and the events with n < k. Without: everything now (what the next seal would cover)."""
    e = c.execute("SELECT id, manifest_sha256, plan_sha256, freeze_sha, git_commit, schema_version FROM experiments WHERE id=?", (exp_id,)).fetchone()
    if e is None:
        raise ExperimentError("experiment %s has not been started" % exp_id)
    exp_row = dict(zip(("id", "manifest_sha256", "plan_sha256", "freeze_sha", "git_commit", "schema_version"), e))
    last = None
    if below_n is not None:
        k = c.execute("SELECT event, last_row_no FROM seal_events WHERE experiment=? AND n=?", (exp_id, below_n)).fetchone()
        if k is None or k[0] != "seal":
            raise ExperimentError("experiment %s has no seal event with n=%r" % (exp_id, below_n))
        last = k[1]
    rows = [json.loads(t, parse_constant=_no_constant) for (t,) in c.execute(
        "SELECT row_json FROM experiment_runs WHERE experiment=?" + ("" if last is None else " AND row_no<=%d" % last) + " ORDER BY row_no", (exp_id,))]
    q = "SELECT %s FROM seal_events WHERE experiment=?" % ", ".join(EVENT_COLS) + (" AND n<?" if below_n is not None else "") + " ORDER BY n"
    events = [dict(zip(EVENT_COLS, r)) for r in c.execute(q, (exp_id,) if below_n is None else (exp_id, below_n))]
    return exp_row, rows, events


def _sha(exp_row, rows, events):
    return hashlib.sha256(canonical_bytes(exp_row, rows, events)).hexdigest()


def snapshot(exp, below_n=None):
    """(ledger rows in commit order, records_sha256) from one read transaction. No argument: everything now, which is what a seal made
    now would pin. below_n=k: the seal with n=k as it was (rows up to its last_row_no, events below k), so an old seal stays
    recomputable after unseals and new rows. Callers that want "the current seal" use sealed_snapshot."""
    with _read_txn(exp.read_conn) as c:
        exp_row, rows, events = _state(c, exp.id, below_n)
    return rows, _sha(exp_row, rows, events)


def gate_state(exp):
    """(latest seal event or None, started, the experiment row's freeze_sha) from one read, for the start gate. Reads only `seal_events` and
    the experiment's own row, and works before the experiment is started."""
    with _read_txn(exp.read_conn) as c:
        ev = c.execute("SELECT n, event, records_sha256 FROM seal_events WHERE experiment=? ORDER BY n DESC LIMIT 1", (exp.id,)).fetchone()
        row = c.execute("SELECT freeze_sha FROM experiments WHERE id=?", (exp.id,)).fetchone()
    return (dict(zip(("n", "event", "records_sha256"), ev)) if ev else None), row is not None, row[0] if row else None


def snapshot_state(exp):
    """(rows, sha, events, experiment row) from one read, for `finish`. When the latest event is a `seal`, rows and sha are that seal's, the sha
    recomputed and not trusted (verify compares it with the seal's own); otherwise everything now. `events` are all of them, in order."""
    with _read_txn(exp.read_conn) as c:
        ev = c.execute("SELECT n, event FROM seal_events WHERE experiment=? ORDER BY n DESC LIMIT 1", (exp.id,)).fetchone()
        exp_row, rows, below = _state(c, exp.id, ev[0] if ev and ev[1] == "seal" else None)
        events = [dict(zip(EVENT_COLS, r)) for r in c.execute("SELECT %s FROM seal_events WHERE experiment=? ORDER BY n" % ", ".join(EVENT_COLS), (exp.id,))]
    return rows, _sha(exp_row, rows, below), events, exp_row


def sealed_state(exp):
    """snapshot_state of a sealed experiment, for `analyse`: refuses an unsealed one, and one whose recomputed sha is not the seal's."""
    state = snapshot_state(exp)
    events = state[2]
    if not events or events[-1]["event"] != "seal":
        raise ExperimentError("experiment %s is not sealed" % exp.id)
    if state[1] != events[-1]["records_sha256"]:
        raise ExperimentError("experiment %s: the recomputed sha %s differs from the seal's %s" % (exp.id, state[1], events[-1]["records_sha256"]))
    return state


def sealed_snapshot(exp):
    """(rows, sha) of the experiment's current seal; see sealed_export."""
    rows_, _, sha = sealed_export(exp)
    return rows_, sha


def sealed_export(exp):
    """(rows, canonical bytes, sha) of the experiment's current seal. Refuses an unsealed experiment, and refuses when the recomputed sha is not
    the recorded records_sha256 (the record was altered behind the triggers)."""
    with _read_txn(exp.read_conn) as c:
        ev = c.execute("SELECT n, event, records_sha256 FROM seal_events WHERE experiment=? ORDER BY n DESC LIMIT 1", (exp.id,)).fetchone()
        if ev is None or ev[1] != "seal":
            raise ExperimentError("experiment %s is not sealed" % exp.id)
        exp_row, rows, events = _state(c, exp.id, ev[0])
    data = canonical_bytes(exp_row, rows, events)
    sha = hashlib.sha256(data).hexdigest()
    if sha != ev[2]:
        raise ExperimentError("experiment %s: the recomputed sha %s differs from the seal's %s" % (exp.id, sha, ev[2]))
    return rows, data, sha


def rows(exp, legacy=False):
    """The ledger rows. legacy=True reads <exp.dir>/ledger.jsonl and nothing else, returning each line as written."""
    if not legacy:
        return snapshot(exp)[0]
    p = os.path.join(str(exp.dir), "ledger.jsonl")
    try:
        with open(p, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
    except OSError as e:
        raise ExperimentError("cannot read the legacy ledger %s: %s" % (p, e)) from e


def read_rejected(exp):
    """The one reader of rejected.jsonl: ([the `row` of each line, or None when the line has none or is not JSON], problem or None).
    A file that is not a regular file, or cannot be read, is a problem."""
    out = []
    path = os.path.join(str(exp.dir), "rejected.jsonl")
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return [], "rejected.jsonl is not a regular file"
        with open(path, "rb") as f:
            for l in f:
                if l.strip():
                    try:
                        r = json.loads(l).get("row")
                    except (ValueError, AttributeError):
                        r = None
                    out.append(r if isinstance(r, dict) else None)
    except FileNotFoundError:
        pass
    except OSError as e:
        return [], "rejected.jsonl cannot be read: %s" % e
    return out, None


def _unknown_cost(row):
    """Why this row's spend is unknown, or None. `cost` must always be a number; a note or probe that ran needs its own cost."""
    if not isinstance(row, dict):
        return "not a row"
    num = lambda v: type(v) in (int, float)
    if not num(row.get("cost")):
        return "no cost"
    if row.get("note_launched") is True and not num(row.get("note_cost")):
        return "a note ran with no note_cost"
    if row.get("probe") and not num(row.get("probe_cost")):
        return "a probe ran with no probe_cost"
    return None


def spend(exp):
    """cost + note_cost + probe_cost over the ledger rows and over the rows in rejected.jsonl (a run whose row was lost still cost money).
    Fails closed: a row or rejected line whose cost is unknown raises, because the dollar ceiling depends on the total."""
    bad, total = [], 0.0
    for r in rows(exp):
        why = _unknown_cost(r)
        if why:
            bad.append("idx %s: %s" % (r.get("idx"), why))
        total += sum(r[k] for k in COSTS if type(r.get(k)) in (int, float))
    rej, problem = read_rejected(exp)
    if problem:
        raise ExperimentError("%s, so the spend is unknown" % problem)
    for n, r in enumerate(rej, 1):
        why = _unknown_cost(r)
        if why:
            bad.append("rejected line %d: %s" % (n, why))
        total += sum(r[k] for k in COSTS if isinstance(r, dict) and type(r.get(k)) in (int, float))
    if bad:
        raise ExperimentError("spend unknown: %s" % "; ".join(bad))
    return total


def seal(exp, expect_sha=None):
    """In one BEGIN IMMEDIATE: refuse while rejected.jsonl has a line, compute the sha from the rows and events as they are, and
    append the seal event. Returns the sha. With `expect_sha` (what a caller verified), refuse when the record is no longer that one."""
    with with_write(exp.conn) as c:
        n = _rejected_count(exp)
        if n:
            raise ExperimentError("%d rejected row(s) in %s/rejected.jsonl: resolve them before sealing" % (n, exp.dir))
        exp_row, rows_, events = _state(c, exp.id)
        if events and events[-1]["event"] == "seal":
            raise ExperimentError("experiment %s is already sealed" % exp.id)
        sha = _sha(exp_row, rows_, events)
        if expect_sha is not None and sha != expect_sha:
            raise ExperimentError("experiment %s changed since it was verified (sha %s, now %s): not sealed" % (exp.id, expect_sha, sha))
        try:
            last = c.execute("SELECT coalesce(max(row_no), 0) FROM experiment_runs WHERE experiment=?", (exp.id,)).fetchone()[0]
            c.execute("INSERT INTO seal_events (experiment, n, event, records_sha256, reason, at, last_row_no) VALUES (?,?,'seal',?,NULL,?,?)",
                      (exp.id, events[-1]["n"] + 1 if events else 1, sha, now(), last))
        except sqlite3.DatabaseError as e:
            raise _refuse_db(e) from e
    return sha


def unseal(exp, reason):
    """Append an `unseal` event with the reason. Deletes nothing."""
    if not isinstance(reason, str) or not reason.strip():
        raise ExperimentError("unseal needs a reason")
    with with_write(exp.conn) as c:
        _, _, events = _state(c, exp.id)
        if not events or events[-1]["event"] != "seal":
            raise ExperimentError("experiment %s is not sealed" % exp.id)
        try:
            c.execute("INSERT INTO seal_events (experiment, n, event, records_sha256, reason, at, last_row_no) VALUES (?,?,'unseal',NULL,?,?,NULL)",
                      (exp.id, events[-1]["n"] + 1, reason.strip(), now()))
        except sqlite3.DatabaseError as e:
            raise _refuse_db(e) from e
