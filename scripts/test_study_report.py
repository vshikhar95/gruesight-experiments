"""Tests for scripts/study_report.py."""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "stage_c"))

import exp_db, exp_ledger, experiment, study_report
from conftest import cheap_freeze, ledger_row, make_world


def test_study_report_renders_comparison_charts_and_escapes_hostile_text(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ws = tmp_path / "ws"
    exp_db.init_db(ws)
    monkeypatch.setenv("PLAYTRACE_WORKSPACE", str(ws))
    monkeypatch.setattr(exp_ledger, "git_commit", lambda path: "a" * 40)

    m = make_world(tmp_path / "repo")
    exp = experiment.load(m)
    cheap_freeze(exp)
    exp_ledger.start(exp)
    exp_ledger.insert_row(exp, ledger_row(1, arm="none", role="reader", model="model-a", steps=10, ticks=500, deaths=2, cost=0.05, end_reason="step_budget"))
    exp_ledger.insert_row(exp, ledger_row(2, arm="ref", role="reader", model="</script><img src=x onerror=alert(1)>", steps=8, ticks=400, deaths=0, cost=0.04, end_reason="goal_reached"))
    exp_ledger.seal(exp)

    out_dir = tmp_path / "report"
    page = study_report.write_report(ws, exp.id, exp.dir, out_dir)
    text = page.read_text(encoding="utf-8")

    assert "<svg" in text
    assert "Arm &amp; Model Summary" in text
    assert "Sealed in DB" in text
    assert "goal_reached" in text and "step_budget" in text
    # Hostile text must be escaped in HTML and in the embedded JSON script tag.
    assert "<img src=x onerror=alert(1)>" not in text
    assert "</script><img" not in text
    exp.close()
