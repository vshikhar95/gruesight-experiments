import sqlite3


def test_python_sqlite_is_new_enough():
    assert sqlite3.sqlite_version_info >= (3, 51, 3), (
        f"SQLite {sqlite3.sqlite_version} is too old (need >= 3.51.3): "
        "run pytest through the uv venv (`make test-python`, see docs/development.md), not /usr/bin/python3"
    )


# ------------------------------------------------------------------ the layer's database opener and tables
import fcntl, hashlib, json, os, re, sqlite3, sys, threading
from pathlib import Path

import pytest

import exp_db, exp_ledger, experiment
from conftest import add_runs, cheap_freeze, ledger_row, make_db, make_world, run_id
from exp_db import ExperimentError

REPO = Path(__file__).resolve().parents[2]
OWN = ("experiments", "experiment_runs", "seal_events")


def raw(ws):
    """A second, plain connection for statements that bypass the Python layer: the database must refuse them itself."""
    return exp_db.connect(ws)


def refused(c, sql, params=(), rule=""):
    with pytest.raises(sqlite3.IntegrityError) as e:
        with exp_db.with_write(c):
            c.execute(sql, params)
    assert rule in str(e.value), str(e.value)


def statements(conn):
    log = []
    conn.set_trace_callback(log.append)
    return log


# ---- openers (C3, the Python half) ----

def test_experiments_db_init_is_idempotent_and_safe(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ws = tmp_path / "fresh_ws"
    p = exp_db.init_db(ws)
    assert p.name == exp_db.DB_FILE and p.is_file()
    assert exp_db.init_db(ws) == p
    c = exp_db.connect(ws, readonly=True)
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    assert tables == set(OWN)
    c.close()


@pytest.mark.parametrize("readonly", [False, True])
def test_openers_set_pragmas(workspace, readonly):
    c = exp_db.connect(workspace, readonly=readonly)
    p = lambda n: c.execute("PRAGMA %s" % n).fetchone()[0]
    assert p("journal_mode") == "wal" and p("synchronous") == 2 and p("fullfsync") == 1 and p("checkpoint_fullfsync") == 1
    assert p("busy_timeout") == 10_000 and p("foreign_keys") == 1 and p("recursive_triggers") == 1
    assert p("application_id") == exp_db.APPLICATION_ID and p("user_version") == exp_db.SCHEMA_VERSION
    assert c.isolation_level is None
    if readonly:
        with pytest.raises(sqlite3.OperationalError):
            c.execute("INSERT INTO experiments (id, manifest_sha256, plan_sha256, git_commit, schema_version) VALUES ('x/y', 'm', 'p', 'c', 1)")
    c.close()


def test_python_refuses_missing_db(tmp_path):
    for ws in (tmp_path / "nowhere", tmp_path):
        ws.mkdir(exist_ok=True)
        for ro in (False, True):
            with pytest.raises(ExperimentError, match="no workspace database"):
                exp_db.connect(ws, readonly=ro)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["nowhere"], "connect created nothing"


def test_a_missing_workspace_variable_says_what_to_do(monkeypatch):
    monkeypatch.delenv("PLAYTRACE_WORKSPACE", raising=False)
    with pytest.raises(ExperimentError) as e:
        exp_db.workspace()
    assert "experiment.py init" in str(e.value) and "synced" in str(e.value)


def test_connect_refuses_unsafe_databases(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for d in exp_db.SYNCED_DIRS:   # the workspace need not exist: the folder rule comes first
        with pytest.raises(ExperimentError, match="sync tool"):
            exp_db.connect(tmp_path / "home" / d / "ws")
    make_db(tmp_path / "foreign", app=0)
    with pytest.raises(ExperimentError, match="not a Playtrace") as e:
        exp_db.connect(tmp_path / "foreign")
    assert str(tmp_path / "foreign") in str(e.value) and "PLAYTRACE_WORKSPACE" in str(e.value), "the message names the file and says what to check"
    make_db(tmp_path / "future", version=999)
    with pytest.raises(ExperimentError, match="schema version 999"):
        exp_db.connect(tmp_path / "future")
    make_db(tmp_path / "rollback", wal=False)
    with pytest.raises(ExperimentError, match="not wal"):
        exp_db.connect(tmp_path / "rollback")
    make_db(tmp_path / "ok")
    monkeypatch.setattr(exp_db, "fs_type", lambda p: "smbfs")
    with pytest.raises(ExperimentError, match="network filesystem"):
        exp_db.connect(tmp_path / "ok")
    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(exp_db, "sqlite_version", lambda: (3, 51, 2))
    with pytest.raises(ExperimentError, match="older than 3.51.3"):
        exp_db.connect(tmp_path / "ok")
    exp_db.connect(tmp_path / "ok", readonly=True).close()   # only writing is refused


def test_fs_type_names_the_local_filesystem(tmp_path):
    if os.uname().sysname == "Darwin":
        assert exp_db.fs_type(tmp_path / "does" / "not" / "exist") in ("apfs", "hfs")


def test_with_write_commits_rolls_back_and_never_nests(workspace):
    c = exp_db.connect(workspace)
    log = statements(c)
    with exp_db.with_write(c):
        c.execute("INSERT INTO experiments (id, manifest_sha256, plan_sha256, git_commit, schema_version) VALUES ('g/x', 'm', 'p', 'c', 1)")
    assert log[0] == "BEGIN IMMEDIATE" and log[-1] == "COMMIT"
    with pytest.raises(RuntimeError):
        with exp_db.with_write(c):
            c.execute("INSERT INTO experiments (id, manifest_sha256, plan_sha256, git_commit, schema_version) VALUES ('g/y', 'm', 'p', 'c', 1)")
            raise RuntimeError
    assert not c.in_transaction and [r[0] for r in c.execute("SELECT id FROM experiments WHERE id IN ('g/x','g/y')")] == ["g/x"]
    with exp_db.with_write(c):
        with pytest.raises(ExperimentError, match="inside a transaction"):
            with exp_db.with_write(c):
                pass
    c.close()


# ---- canonical bytes (C7) ----

CANON_EXP = {"id": "g/e", "manifest_sha256": "m", "plan_sha256": "p", "freeze_sha": None, "git_commit": "c", "schema_version": 1}
CANON_ROWS = [{"idx": 1, "arm": "a", "role": "reader", "status": "ok", "cost": 1e-07, "note_cost": 3.0, "probe_cost": -0.0, "note_failure": "\U0001d11eé"}]
CANON_EVENTS = [{"experiment": "g/e", "n": 1, "event": "seal", "records_sha256": "s", "reason": None, "at": "2026-01-02T03:04:05Z", "last_row_no": 1}]
CANON_PINNED = (
    '{"row":{"format":1},"table":"export"}\n'
    '{"row":{"freeze_sha":null,"git_commit":"c","id":"g/e","manifest_sha256":"m","plan_sha256":"p","schema_version":1},"table":"experiments"}\n'
    '{"row":{"arm":"a","cost":1e-07,"idx":1,"note_cost":3.0,"note_failure":"\U0001d11eé","probe_cost":-0.0,"role":"reader","status":"ok"},"table":"experiment_runs"}\n'
    '{"row":{"at":"2026-01-02T03:04:05Z","event":"seal","experiment":"g/e","last_row_no":1,"n":1,"reason":null,"records_sha256":"s"},"table":"seal_events"}\n'
).encode("utf-8")


def test_canonical_bytes():
    b = exp_ledger.canonical_bytes(CANON_EXP, CANON_ROWS, CANON_EVENTS)
    assert b == CANON_PINNED
    assert b"\xf0\x9d\x84\x9e" in b and b"\\u" not in b, "raw UTF-8, not escaped"
    assert hashlib.sha256(b).hexdigest() == "1612b555b828c8288620a17af8f75cdc7d7ba5f49961610a4858be61d532f698"
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ExperimentError):
            exp_ledger.canonical_bytes(CANON_EXP, [dict(CANON_ROWS[0], cost=bad)], [])
    with pytest.raises(ExperimentError):   # a lone surrogate is not text
        exp_ledger.canonical_bytes(CANON_EXP, [dict(CANON_ROWS[0], note_failure="\ud800")], [])


def test_stored_text_round_trips_into_the_same_bytes(started, workspace):
    exp_ledger.insert_row(started, ledger_row(1, cost=1e-07, note_cost=3.0, probe_cost=-0.0, note_failure="\U0001d11e"))
    stored = raw(workspace).execute("SELECT row_json FROM experiment_runs").fetchone()[0]
    assert "1e-07" in stored and "3.0" in stored and "-0.0" in stored and "\U0001d11e" in stored
    rows, _ = exp_ledger.snapshot(started)
    assert exp_ledger.canon(rows[0]) == stored + "\n"


def test_snapshot_sha_equals_file_sha(started, workspace, tmp_path):
    exp_ledger.insert_row(started, ledger_row(1, cost=0.25))
    exp_ledger.insert_row(started, ledger_row(2, cost=1e-07))
    rows, sha = exp_ledger.snapshot(started)
    c = raw(workspace)
    e = dict(zip(("id", "manifest_sha256", "plan_sha256", "freeze_sha", "git_commit", "schema_version"), c.execute("SELECT * FROM experiments").fetchone()))
    events = [dict(zip(exp_ledger.EVENT_COLS, r)) for r in c.execute("SELECT %s FROM seal_events ORDER BY n" % ", ".join(exp_ledger.EVENT_COLS))]
    f = tmp_path / "records.jsonl"
    f.write_bytes(exp_ledger.canonical_bytes(e, rows, events))
    assert hashlib.sha256(f.read_bytes()).hexdigest() == sha
    assert exp_ledger.seal(started) == sha, "the seal pins the sha snapshot reports before it"


# ---- ledger rows (C4) ----

def test_row_insert_is_one_transaction(started, workspace):
    n = len(started.plan_rows())
    log = statements(started.conn)
    idx = exp_ledger.insert_row(started, {k: v for k, v in ledger_row(0).items() if k != "idx"})
    assert idx == n + 1, "an unplanned row gets max(plan size, highest idx) + 1"
    begins = [i for i, s in enumerate(log) if s.startswith("BEGIN")]
    assert begins == [0] and log[0] == "BEGIN IMMEDIATE" and log[-1] == "COMMIT"
    pick = [i for i, s in enumerate(log) if "max(idx)" in s]
    ins = [i for i, s in enumerate(log) if s.startswith("INSERT INTO experiment_runs")]
    assert len(pick) == 1 and ins and 0 < pick[0] < min(ins) and max(ins) < len(log) - 1, "idx chosen and row written inside the one transaction"
    # a planned row keeps its plan idx; the same idx twice is refused and nothing partial is left
    assert exp_ledger.insert_row(started, ledger_row(2)) == 2
    with pytest.raises(ExperimentError, match="already has a ledger row with idx 2"):
        exp_ledger.insert_row(started, ledger_row(2))
    assert not started.conn.in_transaction
    assert [r["idx"] for r in exp_ledger.rows(started)] == [n + 1, 2]


def test_concurrent_inserts_get_distinct_idx(workspace, tmp_path, clock):
    m = make_world(tmp_path / "repo")
    e = experiment.load(m)
    cheap_freeze(e)
    exp_ledger.start(e)
    got, errs = [], []

    def worker():
        e = experiment.load(m)
        try:
            for _ in range(8):
                got.append(exp_ledger.insert_row(e, {"arm": "none", "role": "reader", "status": "ok"}))
        except Exception as x:   # pragma: no cover
            errs.append(x)
        finally:
            e.close()
    ts = [threading.Thread(target=worker) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    n = len(experiment.load(m).plan_rows())
    assert not errs and sorted(got) == list(range(n + 1, n + 25)), got


def test_string_fields_are_refused(started, workspace):
    bad = [dict(cost="0.12"), dict(note_cost="1"), dict(probe_cost=True), dict(steps="10"), dict(deaths=1.5), dict(chain="1"),
           dict(run_id=7), dict(idx="3"), dict(cost=-1), dict(cost=float("nan")), dict(idx=True), dict(idx=0), dict(reflect_cost=0.1), dict(status=None)]
    for i, kw in enumerate(bad, 1):
        row = ledger_row(3)
        row.update(kw)
        with pytest.raises(ExperimentError):
            exp_ledger.insert_row(started, row)
    assert exp_ledger.rows(started) == []
    assert len(open(started.dir / "rejected.jsonl").read().splitlines()) == len(bad)
    # the schema is the backstop when Python is bypassed
    c = raw(workspace)
    for field, val in (("cost", '"0.12"'), ("note_cost", '"1"'), ("probe_cost", "true"), ("steps", '"10"'), ("idx", '"3"'), ("deaths", "1.5"), ("run_id", "7")):
        refused(c, "INSERT INTO experiment_runs (experiment, row_json) VALUES (?, ?)",
                (started.id, '{"idx":3,"arm":"a","role":"r","status":"ok","%s":%s}' % (field, val) if field != "idx" else '{"idx":"3","arm":"a","role":"r","status":"ok"}'))
    c.close()


def test_rejected_row_blocks_seal(started, monkeypatch):
    exp_ledger.insert_row(started, ledger_row(1))
    synced = []
    real = fcntl.fcntl
    monkeypatch.setattr(fcntl, "fcntl", lambda fd, op, *a: (synced.append(op), real(fd, op, *a))[1])
    with pytest.raises(ExperimentError):
        exp_ledger.insert_row(started, ledger_row(2, cost="0.12"))
    assert sys.platform != "darwin" or synced.count(fcntl.F_FULLFSYNC) >= 2, "the file and its directory get a full flush"   # F_FULLFSYNC exists only on macOS
    line = json.loads((started.dir / "rejected.jsonl").read_text())
    assert line["row"]["cost"] == "0.12" and "cost" in line["error"] and line["at"].endswith("Z")
    with pytest.raises(ExperimentError, match="rejected"):
        exp_ledger.seal(started)
    assert not started.conn.in_transaction
    assert started.conn.execute("SELECT count(*) FROM seal_events").fetchone()[0] == 0
    (started.dir / "rejected.jsonl").write_text("")   # resolved by hand: empty again
    exp_ledger.seal(started)


def test_sealed_experiment_refuses_writes(started, workspace):
    exp_ledger.insert_row(started, ledger_row(1))
    sha = exp_ledger.seal(started)
    with pytest.raises(ExperimentError, match="sealed"):
        exp_ledger.insert_row(started, ledger_row(2))
    assert len(exp_ledger.rows(started)) == 1
    c = raw(workspace)
    rule = "sealed_experiment_is_immutable"
    row = '{"idx":9,"arm":"a","role":"r","status":"ok"}'
    refused(c, "INSERT INTO experiment_runs (experiment, row_json) VALUES (?, ?)", (started.id, row), rule)
    refused(c, "INSERT OR REPLACE INTO experiment_runs (row_no, experiment, row_json) VALUES (1, ?, ?)", (started.id, row), "")
    ao = "experiment_records_are_append_only"
    refused(c, "UPDATE experiment_runs SET row_json = ? WHERE row_no = 1", (row,), ao)
    refused(c, "DELETE FROM experiment_runs", (), ao)
    refused(c, "UPDATE experiments SET freeze_sha = 'x'", (), ao)
    refused(c, "DELETE FROM experiments", (), ao)
    refused(c, "INSERT OR REPLACE INTO experiments (id, manifest_sha256, plan_sha256, git_commit, schema_version) VALUES (?, 'x', 'x', 'x', 1)", (started.id,), rule)
    assert exp_ledger.snapshot(started, below_n=1)[1] == sha
    exp_ledger.start(started)   # an identical start changes nothing, so it is allowed on a sealed experiment


def test_seal_events_are_append_only(started, workspace):
    exp_ledger.insert_row(started, ledger_row(1))
    c = raw(workspace)
    ins = "INSERT INTO seal_events (experiment, n, event, records_sha256, reason, at, last_row_no) VALUES (?, ?, ?, ?, ?, 't', ?)"
    with pytest.raises(ExperimentError, match="not sealed"):
        exp_ledger.unseal(started, "why")
    refused(c, ins, (started.id, 1, "unseal", None, "x", None), "seal_events_alternate")   # the first event must be a seal
    exp_ledger.seal(started)
    with pytest.raises(ExperimentError, match="already sealed"):
        exp_ledger.seal(started)
    refused(c, "UPDATE seal_events SET reason = 'x'", (), "seal_events_are_append_only")
    refused(c, "DELETE FROM seal_events", (), "seal_events_are_append_only")
    refused(c, "INSERT OR REPLACE INTO seal_events (experiment, n, event, records_sha256, at, last_row_no) VALUES (?, 1, 'seal', 'x', 't', 1)", (started.id,), "seal_event")
    refused(c, ins, (started.id, 1, "unseal", None, "x", None), "seal_event_n_is_next")   # stale n
    refused(c, ins, (started.id, 3, "unseal", None, "x", None), "seal_event_n_is_next")   # a gap
    refused(c, ins, (started.id, 2, "seal", "x", None, 1), "seal_events_alternate")    # a double seal
    assert c.execute("SELECT n, event FROM seal_events").fetchall() == [(1, "seal")]
    c.close()


def test_unseal_keeps_history(started):
    exp_ledger.insert_row(started, ledger_row(1))
    sha1 = exp_ledger.seal(started)
    for bad in ("", "   ", None):
        with pytest.raises(ExperimentError, match="reason"):
            exp_ledger.unseal(started, bad)
    exp_ledger.unseal(started, "late row found")
    ev = started.conn.execute("SELECT n, event, records_sha256, reason FROM seal_events ORDER BY n").fetchall()
    assert ev == [(1, "seal", sha1, None), (2, "unseal", None, "late row found")]
    assert len(exp_ledger.rows(started)) == 1, "nothing deleted"
    sha_now = exp_ledger.snapshot(started)[1]
    assert sha_now != sha1, "the history grew, so the bytes changed"
    assert exp_ledger.insert_row(started, ledger_row(2)) == 2   # writable again
    sha2 = exp_ledger.seal(started)
    assert sha2 not in (sha1, sha_now)
    assert [r[0] for r in started.conn.execute("SELECT n FROM seal_events ORDER BY n")] == [1, 2, 3]


def test_old_seal_recomputes(started):
    exp_ledger.insert_row(started, ledger_row(1))
    sha1 = exp_ledger.seal(started)
    exp_ledger.unseal(started, "check")
    exp_ledger.insert_row(started, ledger_row(2))   # a new row after the first seal
    sha_unsealed = exp_ledger.snapshot(started)[1]
    sha3 = exp_ledger.seal(started)
    assert sha_unsealed == sha3, "while unsealed, snapshot returns the sha the next seal will pin"
    assert sha3 != sha1
    rows1, again = exp_ledger.snapshot(started, below_n=1)
    assert again == sha1 and [r["idx"] for r in rows1] == [1], "seal 1 is checked against the rows and events it covered"
    assert exp_ledger.snapshot(started, below_n=3)[1] == sha3
    assert [r["idx"] for r in exp_ledger.sealed_snapshot(started)[0]] == [1, 2]
    for n in (2, 4):
        with pytest.raises(ExperimentError, match="no seal event"):
            exp_ledger.snapshot(started, below_n=n)
    assert exp_ledger.snapshot(started)[1] != sha3, "all events now include the seal itself"


def test_seal_is_per_experiment(new_exp):
    a, b = new_exp("ea"), new_exp("eb")
    exp_ledger.start(a)
    exp_ledger.start(b)
    exp_ledger.insert_row(a, ledger_row(1))
    exp_ledger.insert_row(b, ledger_row(1))
    sha_a = exp_ledger.seal(a)
    assert exp_ledger.insert_row(b, ledger_row(2)) == 2, "b stays writable"
    with pytest.raises(ExperimentError, match="sealed"):
        exp_ledger.insert_row(a, ledger_row(2))
    sha_b = exp_ledger.seal(b)
    ns = b.conn.execute("SELECT experiment, n FROM seal_events ORDER BY experiment").fetchall()
    assert ns == [(a.id, 1), (b.id, 1)] and sha_a != sha_b
    exp_ledger.unseal(a, "a only")
    assert exp_ledger.insert_row(a, ledger_row(2)) == 2
    with pytest.raises(ExperimentError, match="sealed"):
        exp_ledger.insert_row(b, ledger_row(3))
    assert exp_ledger.snapshot(b, below_n=1)[1] == sha_b, "a's unseal did not touch b's bytes"
    assert [r["idx"] for r in exp_ledger.rows(b)] == [1, 2]


def test_ledger_fields_are_generic(workspace):
    names = set(exp_ledger.FIELDS)
    assert not [n for n in names if n.startswith(("reflect_", "writer_", "recognition_"))]
    assert {n for n in names if "cost" in n} - {"cost_basis"} == {"cost", "note_cost", "probe_cost"}   # cost_basis says what a cost means, it is not one
    assert {"transport", "exploratory"} <= names and not names & {"measures", "nb_pre_seq", "nb_post_seq"}
    cols = [r[1] for r in raw(workspace).execute("PRAGMA table_xinfo(experiment_runs)") if r[6]]   # generated columns
    assert {c for c in cols if "cost" in c} == {"cost", "note_cost", "probe_cost"}
    assert set(cols) <= names, "every indexed column is a known ledger field"


def test_start_inserts_once_and_refuses_a_different_plan(exp, new_exp, workspace):
    exp_ledger.start(exp)
    exp_ledger.start(exp)
    r = raw(workspace).execute("SELECT id, manifest_sha256, plan_sha256, freeze_sha, git_commit, schema_version FROM experiments").fetchall()
    assert r == [(exp.id, exp.manifest_sha256, exp_ledger.plan_sha256(exp.plan_rows()), exp_ledger.freeze_sha(exp), "c" * 40, exp_db.SCHEMA_VERSION)]
    other = Path(exp.manifest_path)
    other.write_text(other.read_text() + "# edited\n")
    with pytest.raises(ExperimentError, match="started with manifest"):
        exp_ledger.start(experiment.load(other))
    other.write_text(other.read_text().replace("# edited\n", ""))
    (other.parent / "arms" / "read.toml").write_text('preset = "other"\n')
    with pytest.raises(ExperimentError, match="plan changed"):
        exp_ledger.start(experiment.load(other))


def test_insert_needs_a_started_experiment(exp):
    with pytest.raises(ExperimentError, match="not been started"):
        exp_ledger.insert_row(exp, ledger_row(1))
    with pytest.raises(ExperimentError, match="not been started"):
        exp_ledger.snapshot(exp)


def test_git_commit_is_derived_from_the_repository(tmp_path):
    assert re.fullmatch(r"[0-9a-f]{40}", exp_ledger.git_commit(REPO))
    with pytest.raises(ExperimentError, match="no git commit"):
        exp_ledger.git_commit(tmp_path)


def test_legacy_rows_come_from_the_file_only(started):
    (started.dir).mkdir(parents=True, exist_ok=True)
    (started.dir / "ledger.jsonl").write_text('{"idx": 1, "acts": 3, "reflect_cost": 0.5}\n\n')
    exp_ledger.insert_row(started, ledger_row(1))
    assert exp_ledger.rows(started, legacy=True) == [{"idx": 1, "acts": 3, "reflect_cost": 0.5}]
    assert [r["idx"] for r in exp_ledger.rows(started)] == [1] and "acts" not in exp_ledger.rows(started)[0]
    (started.dir / "ledger.jsonl").unlink()
    with pytest.raises(ExperimentError, match="legacy ledger"):
        exp_ledger.rows(started, legacy=True)


# ---- the plan and the layer boundary ----

def test_plan_bytes_do_not_depend_on_location(tmp_path, monkeypatch):
    a, b = make_world(tmp_path / "one"), make_world(tmp_path / "deeper" / "two" / "checkout")
    assert a.read_bytes() == b.read_bytes()
    ea, eb = experiment.load(a), experiment.load(b)
    ba = "".join(exp_ledger.canon(r) for r in ea.plan_rows())
    assert ba == "".join(exp_ledger.canon(r) for r in eb.plan_rows())
    assert exp_ledger.plan_sha256(ea.plan_rows()) == exp_ledger.plan_sha256(eb.plan_rows())
    assert str(tmp_path) not in ba and not [v for r in ea.plan_rows() for v in r.values() if isinstance(v, str) and v.startswith("/")]
    r = ea.plan_rows()[0]
    assert (r["checkpoint"], r["config"], r["nb"], r["step_budget"]) == ("L", "arms/learn.toml", "ref-c1.jsonl", 40)
    assert [x["idx"] for x in ea.plan_rows()] == list(range(1, 6)) and ea.plan_rows()[-1]["nb_src"] in ("ref-c1.jsonl", None)
    monkeypatch.setenv("PLAYTRACE_WORKSPACE", str(tmp_path / "ws"))
    abs_ = experiment.abs_rows(ea)   # the relay's own view keeps absolute paths: the notebooks are in the experiment directory under the workspace
    assert abs_[0]["nb"].startswith(os.path.realpath(tmp_path / "ws") + "/experiments/game/") and abs_[0]["ckrun"].endswith("/game/runs/ck")


def test_exp_dir_is_under_the_workspace(exp, workspace):
    assert exp.id == "game/t1" and exp.dir == Path(os.path.realpath(workspace)) / "experiments" / "game" / "t1"


def test_experiment_layer_touches_only_its_tables(workspace, authorizer, new_exp):
    exp = new_exp()
    exp_ledger.start(exp)
    exp_ledger.insert_row(exp, ledger_row(1))
    exp_ledger.insert_row(exp, ledger_row(2))
    exp_ledger.snapshot(exp)
    exp_ledger.rows(exp)
    exp_ledger.seal(exp)
    exp_ledger.unseal(exp, "again")
    exp_ledger.seal(exp)
    assert authorizer == set(OWN), "the layer touched exactly its three tables"
    # the callback fires: ATTACH, schema changes, and reads of sqlite_master are all denied
    for c in (exp.conn, exp.read_conn):
        with pytest.raises(sqlite3.DatabaseError, match="not authorized|prohibited"):
            c.execute("SELECT name FROM sqlite_master")
        with pytest.raises(sqlite3.DatabaseError, match="not authorized|prohibited"):
            c.execute("ATTACH DATABASE ':memory:' AS other")
        with pytest.raises(sqlite3.DatabaseError, match="not authorized|prohibited"):
            c.execute("CREATE TABLE sneaky (x)")
    assert "sqlite_master" in authorizer, "the denied read reached the callback"


# ---- the ledger is append-only ----

def test_records_are_append_only_even_when_unsealed(started, workspace):
    exp_ledger.insert_row(started, ledger_row(1))
    c = raw(workspace)
    rule = "experiment_records_are_append_only"
    row = '{"idx":1,"arm":"a","role":"r","status":"ok"}'
    refused(c, "UPDATE experiment_runs SET row_json = ?", (row,), rule)
    refused(c, "DELETE FROM experiment_runs", (), rule)
    refused(c, "INSERT OR REPLACE INTO experiment_runs (row_no, experiment, row_json) VALUES (1, ?, ?)", (started.id, row), rule)
    refused(c, "UPDATE experiments SET git_commit = 'x'", (), rule)
    refused(c, "DELETE FROM experiments", (), rule)
    assert len(exp_ledger.rows(started)) == 1


def test_seal_must_cover_every_row(started, workspace):
    exp_ledger.insert_row(started, ledger_row(1))
    exp_ledger.insert_row(started, ledger_row(2))
    c = raw(workspace)
    ins = "INSERT INTO seal_events (experiment, n, event, records_sha256, reason, at, last_row_no) VALUES (?, 1, 'seal', 'x', NULL, 't', ?)"
    for wrong in (0, 1, 3, None):
        refused(c, ins, (started.id, wrong), "seal_covers_all_rows")
    refused(c, "INSERT INTO seal_events (experiment, n, event, reason, at, last_row_no) VALUES (?, 1, 'unseal', 'r', 't', 2)", (started.id,), "seal_events_alternate")
    exp_ledger.seal(started)
    assert c.execute("SELECT last_row_no FROM seal_events").fetchall() == [(2,)]
    c.close()


def test_sealed_snapshot(started):
    with pytest.raises(ExperimentError, match="not sealed"):
        exp_ledger.sealed_snapshot(started)
    exp_ledger.insert_row(started, ledger_row(1))
    sha = exp_ledger.seal(started)
    rows, got = exp_ledger.sealed_snapshot(started)
    assert got == sha and [r["idx"] for r in rows] == [1]
    exp_ledger.unseal(started, "reopen")
    with pytest.raises(ExperimentError, match="not sealed"):
        exp_ledger.sealed_snapshot(started)


def test_sealed_snapshot_refuses_a_record_altered_behind_the_triggers(started, workspace):
    exp_ledger.insert_row(started, ledger_row(1))
    exp_ledger.seal(started)
    c = raw(workspace)
    for t in ("experiment_records_are_append_only_experiment_runs_update", "sealed_experiment_is_immutable_experiment_runs_insert"):
        c.execute("DROP TRIGGER %s" % t)
    c.execute("INSERT INTO experiment_runs (experiment, row_json) VALUES (?, ?)", (started.id, '{"idx":2,"arm":"a","role":"r","status":"ok"}'))
    assert len(exp_ledger.sealed_snapshot(started)[0]) == 1, "rows after the seal's last_row_no are not part of it"
    c.execute("UPDATE experiment_runs SET row_json = ? WHERE row_no = 1", ('{"idx":1,"arm":"a","role":"r","status":"ok","cost":9}',))
    with pytest.raises(ExperimentError, match="differs"):
        exp_ledger.sealed_snapshot(started)


def test_refused_insert_is_recorded_before_the_rollback(started, monkeypatch):
    seen = []
    real = exp_ledger._reject
    monkeypatch.setattr(exp_ledger, "_reject", lambda exp, row, err: (seen.append(exp.conn.in_transaction), real(exp, row, err))[1])
    exp_ledger.insert_row(started, ledger_row(1))
    with pytest.raises(ExperimentError, match="already has"):
        exp_ledger.insert_row(started, ledger_row(1))      # duplicate idx: fails inside the transaction
    assert seen == [True] and len((started.dir / "rejected.jsonl").read_text().splitlines()) == 1
    with pytest.raises(ExperimentError):
        exp_ledger.insert_row(started, ledger_row(2, cost="x"))   # fails before the transaction
    assert seen == [True, False]


def test_symlinked_database_file_cannot_escape_the_folder_rules(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    make_db(home / "Documents" / "real")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / exp_db.DB_FILE).symlink_to(home / "Documents" / "real" / exp_db.DB_FILE)
    with pytest.raises(ExperimentError, match="sync tool"):
        exp_db.connect(ws)
