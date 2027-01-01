"""Tests for scripts/migrate_experiments_db.py."""
import hashlib, json, sqlite3, sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "stage_c"))

import exp_db, exp_ledger, migrate_experiments_db
from exp_db import ExperimentError

SCHEMA = SCRIPTS.parent / "schema" / "experiments.sql"


def make_legacy_gruesight_db(ws):
    ws.mkdir(parents=True, exist_ok=True)
    db = ws / "gruesight.db"
    c = sqlite3.connect(db, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA.read_text())
    c.execute("PRAGMA application_id=1196577620")  # "GRST"
    c.execute("PRAGMA user_version=3")
    return c, db


def test_migrate_copies_sealed_and_reopened_experiments_and_verifies_hashes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ws = tmp_path / "ws"
    c, src_db = make_legacy_gruesight_db(ws)

    exp_row = ("game/study1", "m1", "p1", "f1", "c" * 40, 3)
    exp_dict = dict(zip(migrate_experiments_db.EXP_COLS, exp_row))
    c.execute("INSERT INTO experiments VALUES (?, ?, ?, ?, ?, ?)", exp_row)

    r1 = {"idx": 1, "arm": "none", "role": "reader", "status": "ok", "steps": 10, "deaths": 1, "cost": 0.12}
    r2 = {"idx": 2, "arm": "notes", "role": "reader", "status": "ok", "steps": 12, "deaths": 0, "cost": 0.15}
    c.execute("INSERT INTO experiment_runs (row_no, experiment, row_json) VALUES (1, ?, ?)", (exp_row[0], json.dumps(r1, sort_keys=True, separators=(",", ":"))))
    sha1 = hashlib.sha256(exp_ledger.canonical_bytes(exp_dict, [r1], [])).hexdigest()
    ev1 = (exp_row[0], 1, "seal", sha1, None, "2026-01-01T00:00:00Z", 1)
    ev2 = (exp_row[0], 2, "unseal", None, "add second run", "2026-01-01T00:01:00Z", None)
    c.execute("INSERT INTO seal_events VALUES (?, ?, ?, ?, ?, ?, ?)", ev1)
    c.execute("INSERT INTO seal_events VALUES (?, ?, ?, ?, ?, ?, ?)", ev2)

    c.execute("INSERT INTO experiment_runs (row_no, experiment, row_json) VALUES (2, ?, ?)", (exp_row[0], json.dumps(r2, sort_keys=True, separators=(",", ":"))))
    prior = [dict(zip(exp_ledger.EVENT_COLS, ev1)), dict(zip(exp_ledger.EVENT_COLS, ev2))]
    sha2 = hashlib.sha256(exp_ledger.canonical_bytes(exp_dict, [r1, r2], prior)).hexdigest()
    ev3 = (exp_row[0], 3, "seal", sha2, None, "2026-01-01T00:02:00Z", 2)
    c.execute("INSERT INTO seal_events VALUES (?, ?, ?, ?, ?, ?, ?)", ev3)
    c.close()

    before_src = src_db.read_bytes()
    summary = migrate_experiments_db.migrate(ws)
    assert summary["experiments"] == 1
    assert summary["experiment_runs"] == 2
    assert summary["seal_events"] == 3
    assert summary["verified_seals"] == 2
    assert src_db.read_bytes() == before_src, "gruesight.db must never be modified"

    dst = exp_db.connect(ws, readonly=True)
    assert dst.execute("SELECT count(*) FROM experiment_runs").fetchone()[0] == 2
    dst.close()

    # Refuses to overwrite an existing experiments.db.
    with pytest.raises(ExperimentError, match="already exists"):
        migrate_experiments_db.migrate(ws)


def test_migrate_fails_closed_and_cleans_up_on_bad_seal_hash(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ws = tmp_path / "ws"
    c, _ = make_legacy_gruesight_db(ws)
    c.execute("INSERT INTO experiments VALUES ('g/bad', 'm', 'p', NULL, 'c', 3)")
    c.execute("INSERT INTO experiment_runs (row_no, experiment, row_json) VALUES (1, 'g/bad', '{\"idx\":1,\"arm\":\"a\",\"role\":\"reader\",\"status\":\"ok\"}')")
    c.execute("INSERT INTO seal_events VALUES ('g/bad', 1, 'seal', 'deadbeef', NULL, '2026-01-01T00:00:00Z', 1)")
    c.close()

    with pytest.raises(ExperimentError, match="seal verification failed"):
        migrate_experiments_db.migrate(ws)
    assert not (ws / exp_db.DB_FILE).exists(), "failed migration must leave no partial experiments.db"


def test_migrate_falls_back_to_legacy_playtrace_db(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ws = tmp_path / "ws"
    c, src_db = make_legacy_gruesight_db(ws)
    c.execute("INSERT INTO experiments VALUES ('g/legacy', 'm', 'p', NULL, 'c', 3)")
    c.close()
    src_db.rename(ws / "playtrace.db")
    summary = migrate_experiments_db.migrate(ws)
    assert summary["experiments"] == 1
    dst = exp_db.connect(ws, readonly=True)
    assert dst.execute("SELECT id FROM experiments").fetchall() == [("g/legacy",)]
    dst.close()
