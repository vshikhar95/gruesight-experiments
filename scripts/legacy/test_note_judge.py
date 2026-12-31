"""pytest entry for note_judge.py's own self-test (emit, sample, parse, ingest, and the owner-label join for csv and `playtrace view --label` jsonl)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import note_judge


def test_self_test():
    note_judge.test()
