"""The canonical export of a sealed experiment: <exp.dir>/records.jsonl (design D5, D14, C7)."""
import json, os, stat

import exp_ledger
from exp_db import ExperimentError


def _git_marker(d):
    """Whether directory `d` holds a `.git` entry that may mark a repository or a linked work tree. Only a real directory that is listed and
    found empty does not (some cloud sandboxes mount one at /tmp); a marker that cannot be inspected counts."""
    git = os.path.join(d, ".git")
    try:
        if not stat.S_ISDIR(os.lstat(git).st_mode):
            return True
        with os.scandir(git) as entries:
            return next(entries, None) is not None
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


def _git_root(directory):
    """The nearest ancestor of realpath(directory) holding a `.git` marker (_git_marker), or None. No git subprocess."""
    d = os.path.realpath(directory)
    while True:
        if _git_marker(d):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def write_records(exp):
    """Write the current seal's canonical bytes to <exp.dir>/records.jsonl, atomically. Returns (path, sha). Refuses an unsealed
    experiment (ExperimentError) and a directory inside a git work tree (the file is derived and must not be committed by accident)."""
    if exp.m.get("plumbing"):
        raise ExperimentError("experiment %s is a plumbing run on the mock game: its records are never exported as a result" % exp.id)
    _, data, sha = exp_ledger.sealed_export(exp)
    d = str(exp.dir)
    root = _git_root(d) if os.path.isdir(d) else _git_root(os.path.dirname(d))
    if root:
        raise ExperimentError("refusing to write records.jsonl inside the git work tree %s" % root)
    return atomic_write(d, "records.jsonl", data), sha


def base_rate_bytes(exp):
    """The pilot's base-rate file for [rehearsal] base_rate, built from the sealed rows: {"records_sha256", "runs": [{steps, ticks, deaths, episodes (a count),
    end_reason, turn_cap (hit), run_id, run_sha256}]}. Refuses an unsealed experiment. Numbers are copied from the rows, never typed."""
    rows, _, sha = exp_ledger.sealed_export(exp)
    runs = [{"steps": r["steps"], "ticks": r["ticks"], "deaths": r["deaths"], "episodes": len(r["episodes"]), "end_reason": r["end_reason"],
             "turn_cap": r["end_reason"] == "turn_cap", "run_id": r["run_id"], "run_sha256": r["run_sha256"]} for r in rows]
    return (json.dumps({"records_sha256": sha, "runs": runs}, indent=1, sort_keys=True) + "\n").encode(), sha


def atomic_write(directory, name, data):
    """Write bytes to <directory>/<name>: a temporary file in the same directory, full flush, os.replace, full flush of the directory.
    A crash leaves the old file or the new one, never a mix. Returns the path."""
    d = str(directory)
    os.makedirs(d, exist_ok=True)
    path, tmp = os.path.join(d, name), os.path.join(d, ".%s.tmp" % name)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            exp_ledger.full_flush(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    dfd = os.open(d, os.O_RDONLY)
    try:
        exp_ledger.full_flush(dfd)
    finally:
        os.close(dfd)
    return path
