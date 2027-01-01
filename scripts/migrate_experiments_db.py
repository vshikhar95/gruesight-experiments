#!/usr/bin/env python3
"""One-time verified migration of experiment tables from `$GRUESIGHT_WORKSPACE/gruesight.db`
into `$GRUESIGHT_WORKSPACE/experiments.db`.

Leaves `gruesight.db` untouched (opened read-only). Replays rows and seal/unseal events in
chronological order through `experiments.db`'s own triggers, then re-verifies every sealed
experiment's `records_sha256` against `exp_ledger.canonical_bytes`.
"""
import argparse, hashlib, json, os, sqlite3, sys
from pathlib import Path

STAGE = Path(__file__).resolve().parent / "stage_c"
sys.path.insert(0, str(STAGE))
import exp_db, exp_ledger
from exp_db import ExperimentError

EXP_COLS = ("id", "manifest_sha256", "plan_sha256", "freeze_sha", "git_commit", "schema_version")


def _table_exists(conn, name):
    return conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()[0] > 0


def migrate(workspace_dir):
    ws = Path(os.path.realpath(os.path.join(os.getcwd(), workspace_dir)))
    src_path = ws / "gruesight.db"
    if not src_path.is_file() and (ws / "playtrace.db").is_file():
        src_path = ws / "playtrace.db"
    dst_path = ws / exp_db.DB_FILE
    if not src_path.is_file():
        raise ExperimentError(f"no source database at {src_path}")
    if dst_path.exists():
        raise ExperimentError(f"target {dst_path} already exists; move it aside before migrating")

    src = sqlite3.connect(f"{src_path.as_uri()}?mode=ro", uri=True, isolation_level=None)
    try:
        for tbl in ("experiments", "experiment_runs", "seal_events"):
            if not _table_exists(src, tbl):
                raise ExperimentError(f"source {src_path} has no `{tbl}` table to migrate")
        exps = src.execute(
            "SELECT id, manifest_sha256, plan_sha256, freeze_sha, git_commit, schema_version "
            "FROM experiments ORDER BY id"
        ).fetchall()
        all_runs = src.execute(
            "SELECT row_no, experiment, row_json FROM experiment_runs ORDER BY row_no"
        ).fetchall()
        all_seals = src.execute(
            "SELECT experiment, n, event, records_sha256, reason, at, last_row_no "
            "FROM seal_events ORDER BY experiment, n"
        ).fetchall()
    finally:
        src.close()

    exp_db.init_db(ws)
    dst = exp_db.connect(ws)
    try:
        runs_by_exp = {}
        for row_no, eid, rj in all_runs:
            runs_by_exp.setdefault(eid, []).append((row_no, rj))
        seals_by_exp = {}
        for row in all_seals:
            seals_by_exp.setdefault(row[0], []).append(row)

        with exp_db.with_write(dst):
            for e in exps:
                dst.execute(
                    "INSERT INTO experiments (id, manifest_sha256, plan_sha256, freeze_sha, git_commit, schema_version) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    e,
                )
            for e in exps:
                eid = e[0]
                runs = runs_by_exp.get(eid, [])
                seals = seals_by_exp.get(eid, [])
                pos = 0
                for s in seals:
                    _, n, ev, sha, reason, at, last_row_no = s
                    if ev == "seal":
                        while pos < len(runs) and runs[pos][0] <= last_row_no:
                            dst.execute(
                                "INSERT INTO experiment_runs (row_no, experiment, row_json) VALUES (?, ?, ?)",
                                (runs[pos][0], eid, runs[pos][1]),
                            )
                            pos += 1
                    dst.execute(
                        "INSERT INTO seal_events (experiment, n, event, records_sha256, reason, at, last_row_no) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        s,
                    )
                while pos < len(runs):
                    dst.execute(
                        "INSERT INTO experiment_runs (row_no, experiment, row_json) VALUES (?, ?, ?)",
                        (runs[pos][0], eid, runs[pos][1]),
                    )
                    pos += 1

        # Verify row counts and every seal event's records_sha256.
        assert dst.execute("SELECT count(*) FROM experiments").fetchone()[0] == len(exps)
        assert dst.execute("SELECT count(*) FROM experiment_runs").fetchone()[0] == len(all_runs)
        assert dst.execute("SELECT count(*) FROM seal_events").fetchone()[0] == len(all_seals)

        verified_seals = 0
        for e in exps:
            eid = e[0]
            exp_dict = dict(zip(EXP_COLS, e))
            seals = seals_by_exp.get(eid, [])
            for s in seals:
                _, n, ev, expected_sha, _, _, last_row_no = s
                if ev != "seal":
                    continue
                prior_events = [
                    dict(zip(exp_ledger.EVENT_COLS, r))
                    for r in dst.execute(
                        "SELECT %s FROM seal_events WHERE experiment = ? AND n < ? ORDER BY n"
                        % ", ".join(exp_ledger.EVENT_COLS),
                        (eid, n),
                    ).fetchall()
                ]
                covered_rows = [
                    json.loads(r[0])
                    for r in dst.execute(
                        "SELECT row_json FROM experiment_runs WHERE experiment = ? AND row_no <= ? ORDER BY row_no",
                        (eid, last_row_no),
                    ).fetchall()
                ]
                got_sha = hashlib.sha256(
                    exp_ledger.canonical_bytes(exp_dict, covered_rows, prior_events)
                ).hexdigest()
                if got_sha != expected_sha:
                    raise ExperimentError(
                        f"seal verification failed for {eid} (n={n}): expected {expected_sha}, got {got_sha}"
                    )
                verified_seals += 1
        return {
            "source": str(src_path),
            "target": str(dst_path),
            "experiments": len(exps),
            "experiment_runs": len(all_runs),
            "seal_events": len(all_seals),
            "verified_seals": verified_seals,
        }
    except BaseException:
        dst.close()
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(dst_path) + suffix)
            if p.exists():
                p.unlink()
        raise
    finally:
        dst.close()


def main():
    ap = argparse.ArgumentParser(description="Migrate experiment tables from gruesight.db to experiments.db")
    ap.add_argument("--workspace", default=os.environ.get("GRUESIGHT_WORKSPACE"), help="workspace directory (default: $GRUESIGHT_WORKSPACE)")
    args = ap.parse_args()
    if not args.workspace:
        ap.error("--workspace or GRUESIGHT_WORKSPACE is required")
    summary = migrate(args.workspace)
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
