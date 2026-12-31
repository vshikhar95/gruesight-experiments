"""C7: the canonical export file."""
import hashlib, json, subprocess, sys
from pathlib import Path

import pytest

import exp_export, exp_ledger, exp_rehearsal
from conftest import ledger_row
from exp_db import ExperimentError

CLI = Path(__file__).with_name("experiment.py")


def sealed(started):
    exp_ledger.insert_row(started, ledger_row(1))
    exp_ledger.insert_row(started, ledger_row(2))
    return started, exp_ledger.seal(started)


def test_export_file_matches_seal(started):
    exp, sha = sealed(started)
    path, got = exp_export.write_records(exp)
    assert Path(path) == exp.dir / "records.jsonl" and got == sha
    assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == sha
    assert Path(path).read_bytes().splitlines()[0] == b'{"row":{"format":1},"table":"export"}'
    assert sorted(p.name for p in exp.dir.iterdir() if p.name.startswith(".")) == [], "no temporary file is left"
    assert exp_export.write_records(exp) == (path, sha), "writing again replaces the file with the same bytes"


def test_export_refuses_unsealed(started):
    with pytest.raises(ExperimentError, match="not sealed"):
        exp_export.write_records(started)
    assert not (started.dir / "records.jsonl").exists()


def test_export_refuses_git_work_tree(started, tmp_path):
    exp, _ = sealed(started)
    (tmp_path / ".git").write_text("gitdir: elsewhere\n")   # a file counts, as in a worktree
    with pytest.raises(ExperimentError, match="git work tree"):
        exp_export.write_records(exp)
    assert not (exp.dir / "records.jsonl").exists()


def test_export_allows_an_empty_git_directory_above(started, tmp_path):
    exp, _ = sealed(started)
    (tmp_path / ".git").mkdir()
    exp_export.write_records(exp)


def test_export_after_unseal_and_reseal_writes_new_sha(started):
    exp, sha1 = sealed(started)
    exp_ledger.unseal(exp, "why")
    with pytest.raises(ExperimentError):
        exp_export.write_records(exp)
    sha2 = exp_ledger.seal(exp)
    assert sha2 != sha1 and exp_export.write_records(exp)[1] == sha2


def test_cli_export(started):
    exp, sha = sealed(started)
    r = subprocess.run([sys.executable, str(CLI), "export", exp.manifest_path], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [str(exp.dir / "records.jsonl"), sha]


def test_base_rate_file_comes_from_sealed_rows_and_loads(started, tmp_path):
    with pytest.raises(ExperimentError, match="not sealed"):
        exp_export.base_rate_bytes(started)
    for i, end in ((1, "step_budget"), (2, "turn_cap")):
        exp_ledger.insert_row(started, ledger_row(i, ticks=100 * i, episodes=[{}] * i, end_reason=end, run_sha256="%064x" % i))
    exp, sha = started, exp_ledger.seal(started)
    data, got = exp_export.base_rate_bytes(exp)
    assert got == sha
    doc = json.loads(data)
    assert doc["records_sha256"] == sha and len(doc["runs"]) == 2
    assert [(r["steps"], r["ticks"], r["deaths"], r["episodes"], r["end_reason"], r["turn_cap"], r["run_sha256"]) for r in doc["runs"]] == [
        (10, 100, 1, 1, "step_budget", False, "%064x" % 1), (10, 200, 1, 2, "turn_cap", True, "%064x" % 2)]
    path = tmp_path / "base-rate.json"
    path.write_bytes(data)
    exp.m["rehearsal"] = {"base_rate": str(path)}
    assert exp_rehearsal.read_base_rate(exp)["runs"] == 2   # the existing loader accepts it
