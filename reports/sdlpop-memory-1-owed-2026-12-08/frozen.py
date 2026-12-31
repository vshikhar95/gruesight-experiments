"""Load the frozen memory-1 analysis code from git history, checked by hash (never the current tree's copy).
STUDY_DIR env var overrides where the run data lives."""
import hashlib, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COMMIT = "f5cb12a"
SHA = "6e5797e65bfa6f4a7a7e684097670fcb893b3093b7ea16c3f016cba96ee6b8bb"   # study_analyze.py, prereg section 4
STUDY_DIR = os.path.expanduser(os.environ.get("STUDY_DIR", "~/dev/personal/sdlpop/runs/studies/sdlpop-memory-1"))
LEDGER = os.path.join(STUDY_DIR, "ledger.jsonl")


def load():
    """Extract scripts/ at COMMIT into a temp dir and return the study_analyze module."""
    d = tempfile.mkdtemp(prefix="frozen-")
    root = subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"], check=True, capture_output=True, text=True).stdout.strip()
    tar = subprocess.run(["git", "-C", root, "archive", COMMIT, "scripts"], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", d], input=tar, check=True)
    path = os.path.join(d, "scripts", "stage_c", "study_analyze.py")
    got = hashlib.sha256(open(path, "rb").read()).hexdigest()
    assert got == SHA, "frozen study_analyze.py hash mismatch: " + got
    sys.path.insert(0, os.path.dirname(path))
    sys.dont_write_bytecode = True
    import study_analyze
    return study_analyze
