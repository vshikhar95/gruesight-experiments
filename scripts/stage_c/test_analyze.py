"""analyze.py (the outcome tables of a ledger) and cycle_status.py's self-test. Expected values are worked out by hand in the comments."""
import json, subprocess, sys
from pathlib import Path

import analyze

HERE = Path(__file__).resolve().parent
INF = float("inf")


def test_cycle_status_self_test():
    subprocess.run([sys.executable, "-I", str(HERE / "cycle_status.py"), "--test"], check=True)


def test_only_ok_rows_are_analysed(tmp_path):
    # a row without a status is from before the guard and counts as ok
    rows = [{"arm": "N", "status": s, "max_hold": h, "target_reached": True} for s, h in
            [("ok", 5), ("INVALID_model", 99), ("unknown_model", 98), ("INVALID_replay", 97), ("no_agent_log", 96)]] + [{"arm": "N", "max_hold": 7}]
    assert analyze.vals(rows, "N", "max_hold") == [5.0, 7.0]
    p = tmp_path / "c.json"
    p.write_text(json.dumps(rows))
    r = subprocess.run([sys.executable, "-I", str(HERE / "analyze.py"), str(p), "--md", "max_hold"], capture_output=True, text=True, check=True)
    assert "| N | 2 | 1/2 |" in r.stdout and "dropped 4 of 6" in r.stderr, (r.stdout, r.stderr)


def test_missing_values():
    R = [{"arm": "A", "attempts_to_target": None, "max_hold": None, "progress_x": None, "status": "ok"}, {"arm": "A", "attempts_to_target": 3, "max_hold": 20, "progress_x": 5.5},
         {"arm": "A", "attempts_to_target": 1, "max_hold": 9, "status": "INVALID_model"}, {"arm": "A", "attempts_to_target": 1, "status": "unknown_model"}]
    assert analyze.vals(R, "A", "attempts_to_target") == [INF, 3.0]  # never reached = censored; invalid rows dropped
    assert analyze.vals(R, "A", "max_hold") == [20.0]  # no jumps = unknown, not +inf
    assert analyze.vals(R, "A", "progress_x") == [0.0, 5.5]


def test_table_counts_valid_rows_only():
    R = [{"arm": "N", "target_reached": True, "status": "ok"}, {"arm": "N", "target_reached": True, "status": "INVALID_model"}]
    assert analyze.md(R, ["max_hold"]).split("\n")[2].startswith("| N | 1 | 1/1 |")


def test_stats():  # x=[1,2] vs y=[3,4]: 6 relabelings, 2 as extreme (the two perfect splits) -> p 1/3; delta -1
    assert abs(analyze.mwu_exact([1, 2], [3, 4]) - 1 / 3) < 1e-12 and analyze.cliff([1, 2], [3, 4]) == -1
    assert analyze.cliff([2, 2], [2, 2]) == 0 and analyze.mwu_exact([2, 2], [2, 2]) == 1  # all tied
    assert analyze.cliff([5, INF], [INF, INF]) == -0.5  # pairs: 5<inf x2 (-1 each), inf==inf x2 (0): -2/4
    assert analyze.quant([1, 2, 3, 4], .5) == 2.5 and analyze.quant([1, 2, INF, INF], .25) == 1.75 and analyze.quant([1, INF], .5) == INF
    lo, hi = analyze.boot_ci([1, 2, 3, 4, 5], [4, 5, 6, 7, 8])
    assert -1 <= lo < hi <= 1 and analyze.boot_ci([1, 2, 3, 4, 5], [4, 5, 6, 7, 8]) == (lo, hi)
