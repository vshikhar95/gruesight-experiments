"""The MLflow exporter (design D10, disputes 2 and 12). The tests that need MLflow itself are skipped without it: `make test-mlflow` runs them."""
import json, shutil, sqlite3, sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "stage_c"))
import exp_export, exp_ledger, exp_verify
import mlflow_export
from conftest import authorizer, clock, exp, fake_bin, ledger_row, new_exp, started, workspace   # noqa: F401 (fixtures)
from exp_db import DB_FILE, ExperimentError

SECRET = "OBSERVATION-TEXT-SENTINEL " * 20   # free text: must never reach MLflow


def store(tmp_path):
    return "sqlite:///%s" % (tmp_path / "store" / "mlflow.db")


def sealed_file(exp, n=3):
    """Rows with every kind of field, free text planted where the ledger and the export allow it; sealed, exported."""
    for i in range(1, n + 1):
        exp_ledger.insert_row(exp, ledger_row(
            i, arm="none" if i < n else "ref", model="claude-haiku-5-5", transport="mcp", ticks=100, end_reason="step_budget",
            note_method="lm", note_ok=False, note_failure=SECRET, nb_read={"name": "n.jsonl", "entries": 2, "sha256": "a" * 64, "chain_try": 1},
            wall_start="2026-12-01T06:38:45Z", wall_end="2026-12-01T06:40:16Z",
            episodes=[{"steps": 4, "ticks": 40, "end": "terminated", "outcome": "death"}, {"steps": 6, "ticks": 60, "end": "truncated", "outcome": None}]))
    exp_ledger.seal(exp)
    exp_ledger.unseal(exp, SECRET)   # the reason lands in the export as part of the earlier seal events
    exp_ledger.seal(exp)
    return exp_export.write_records(exp)


@pytest.fixture
def logged(monkeypatch):
    """Capture what would be sent, so a test of what is read and sent needs no MLflow."""
    got = []
    monkeypatch.setattr(mlflow_export, "write", lambda *a: got.append(a) or True)
    return got


def test_mlflow_refuses_unsealed(started, tmp_path, logged):
    path, _ = sealed_file(started)
    exp_ledger.unseal(started, "reopened")
    # the file and a stale status.json both still say sealed: only the database row counts
    (started.dir / "status.json").write_text(json.dumps({"sealed": True}))
    with pytest.raises(ExperimentError, match="not sealed"):
        mlflow_export.export(path, store(tmp_path))
    exp_ledger.insert_row(started, ledger_row(4))
    exp_ledger.seal(started)   # sealed again, but the file is the old one
    with pytest.raises(ExperimentError, match="differs from the seal"):
        mlflow_export.export(path, store(tmp_path))
    path = exp_export.write_records(started)[0]   # current again, then edited by hand
    before = Path(path).read_bytes()
    Path(path).write_bytes(before.replace(b'"deaths":1', b'"deaths":0'))
    assert Path(path).read_bytes() != before
    with pytest.raises(ExperimentError, match="differs from the seal"):
        mlflow_export.export(path, store(tmp_path))
    assert not logged and not (tmp_path / "store").exists()


def test_mlflow_reads_only_the_export_and_seal_row(started, tmp_path, authorizer, logged):
    path, sha = sealed_file(started)
    alone = tmp_path / "alone" / "records.jsonl"
    alone.parent.mkdir()
    shutil.copy(path, alone)
    shutil.rmtree(started.dir)                              # no status.json, notebooks or run files
    shutil.rmtree(Path(started.manifest_path).parent)       # no manifest, arm configs or freeze record
    authorizer.clear()
    assert mlflow_export.export(alone, store(tmp_path))[1:] == (sha, 3, True)
    assert authorizer == {"seal_events"}


def test_mlflow_payload_has_the_filters_and_no_text(started, tmp_path, logged):
    path, sha = sealed_file(started)
    mlflow_export.export(path, store(tmp_path))
    (_, exp_id, got_sha, tags, runs), = logged
    assert (exp_id, got_sha) == (started.id, sha)
    run = runs[0]
    assert run["name"] == "none-reader-1"
    assert {k: run["params"][k] for k in ("game", "arm", "model", "transport")} == {"game": "game", "arm": "none", "model": "claude-haiku-5-5", "transport": "mcp"}
    assert run["tags"]["records_sha256"] == sha and run["tags"]["experiment"] == started.id
    assert [m for m in run["metrics"] if m[0] == "episode_death"] == [("episode_death", 1, 1), ("episode_death", 0, 2)]
    assert "OBSERVATION" not in json.dumps([tags, runs])


def test_mlflow_payload_has_who_played_and_the_effective_settings(started, tmp_path, logged):
    played = {"connector": "codex-cli", "provider": "openai", "player_model": "gpt-5", "cost_basis": "subscription", "preset": "read", "tokens_in": 120, "tokens_out": 30,
              "run_config_sha256": "b" * 64, "budget_shown": "start", "claims_told": True, "note_limit": 250, "turn_cap": 120, "step_deadline_secs": 300, "rebuild_secs": 600,
              "data_policy": {"view": True, "store": True, "train": False, "derived": "default-open"}}
    exp_ledger.insert_row(started, ledger_row(1, **played))
    exp_ledger.insert_row(started, ledger_row(2))   # a row of before the player tables
    exp_ledger.seal(started)
    mlflow_export.export(exp_export.write_records(started)[0], store(tmp_path))
    (_, _, _, _, runs), = logged
    p = runs[0]
    assert {k: p["params"][k] for k in ("connector", "provider", "player_model", "cost_basis", "preset", "budget_shown", "claims_told", "note_limit", "turn_cap", "step_deadline_secs", "rebuild_secs")} == {
        "connector": "codex-cli", "provider": "openai", "player_model": "gpt-5", "cost_basis": "subscription", "preset": "read", "budget_shown": "start", "claims_told": True, "note_limit": 250,
        "turn_cap": 120, "step_deadline_secs": 300, "rebuild_secs": 600}
    assert p["tags"]["run_config_sha256"] == "b" * 64 and {(k, v) for k, v, _ in p["metrics"]} >= {("tokens_in", 120), ("tokens_out", 30)}
    assert "data_policy" not in p["params"] and "data_policy" not in p["tags"] and "OBSERVATION" not in json.dumps(p)
    assert runs[1]["params"]["connector"] == "claude-cli" and "provider" not in runs[1]["params"], "connector is claude-cli when the row has none; nothing else is invented"


@pytest.mark.parametrize("bad", [{"model": "m" * 201}, {"nb_read": {"sha256": {"text": "hidden"}}}, {"nb_read": {"entries": "x"}}, {"episodes": [1]}, {"wall_start": ""}])
def test_mlflow_refuses_text_and_odd_values_before_writing(started, tmp_path, logged, bad):
    exp_ledger.insert_row(started, ledger_row(1, **bad))
    exp_ledger.seal(started)
    with pytest.raises(ExperimentError, match="refusing to send|cannot be exported"):
        mlflow_export.export(exp_export.write_records(started)[0], store(tmp_path))
    assert not logged


@pytest.mark.parametrize("bad", ["http://example.test:5000", "sqlite:///", "sqlite:///{tmp}/" + DB_FILE, "sqlite:///{tmp}/Experiments.DB", "sqlite:///{tmp}/Gruesight.DB", "sqlite:///{tmp}/Playtrace.DB", "sqlite:///{tmp}/gruesight%2Edb", "sqlite:///{tmp}/a%20b.db", "sqlite:///{tmp}/repo/mlflow.db"])
def test_mlflow_refuses_a_store_that_is_not_a_local_file_of_its_own(tmp_path, bad):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    with pytest.raises(ExperimentError):
        mlflow_export.store_file(bad.format(tmp=tmp_path))


def test_mlflow_sends_no_text(started, tmp_path):
    pytest.importorskip("mlflow")
    path, _ = sealed_file(started)
    mlflow_export.export(path, store(tmp_path))
    db = tmp_path / "store" / "mlflow.db"
    c = sqlite3.connect(db)
    for table in ("experiments", "experiment_tags", "runs", "params", "tags", "metrics", "latest_metrics"):
        for row in c.execute("SELECT * FROM %s" % table):
            for v in row:
                assert not isinstance(v, str) or (len(v) <= 250 + len(str(tmp_path)) and "OBSERVATION" not in v), (table, v)
    assert c.execute("SELECT count(*) FROM params").fetchone()[0] > 0
    c.close()
    assert all(b"OBSERVATION" not in f.read_bytes() for f in db.parent.rglob("*") if f.is_file())
    assert not (Path.cwd() / "mlruns").exists()


def test_mlflow_run_counts_match_verify_and_re_export_adds_nothing(started, tmp_path, fake_bin):
    mlflow = pytest.importorskip("mlflow")
    path, sha = sealed_file(started)
    verdict = exp_verify.verify(started, exp_ledger.snapshot_state(started), fake_bin({}))
    want = {arm: sum(role["present"] for role in roles.values()) for arm, roles in verdict.counts.items()}
    assert mlflow_export.export(path, store(tmp_path))[3] is True
    assert mlflow_export.export(path, store(tmp_path))[3] is False
    client = mlflow.MlflowClient(tracking_uri=store(tmp_path))
    e = client.get_experiment_by_name(started.id)
    assert e.tags["records_sha256"] == sha
    runs = client.search_runs([e.experiment_id])
    assert Counter(r.data.params["arm"] for r in runs) == Counter({k: v for k, v in want.items() if v})
    assert len(client.search_runs([e.experiment_id], "params.model = 'claude-haiku-5-5' and params.arm = 'ref'")) == 1
    assert len(client.search_runs([e.experiment_id], "params.connector = 'claude-cli'")) == 3, "rows with no connector are claude-cli"
    death = client.get_metric_history(runs[0].info.run_id, "episode_death")
    assert sorted((m.step, m.value) for m in death) == [(1, 1.0), (2, 0.0)]
    exp_ledger.unseal(started, "more")
    exp_ledger.insert_row(started, ledger_row(4))
    exp_ledger.seal(started)
    with pytest.raises(ExperimentError, match="delete that file"):
        mlflow_export.export(exp_export.write_records(started)[0], store(tmp_path))
    assert len(client.search_runs([e.experiment_id])) == 3
