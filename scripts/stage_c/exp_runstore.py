"""The experiment layer's CLI+JSON seam to core `gruesight`. It never opens `gruesight.db` directly.
The binary path is always an argument here; the CLIs resolve it once with `resolve_bin`."""
import json, os, shutil, subprocess
from pathlib import Path

import exp_db
from exp_db import ExperimentError

COUNT_KEYS = ("steps", "ticks", "deaths", "end_reason", "transport", "step_grain", "first_death_step", "episodes", "run_sha256", "turns_sha256")   # RunCounts in src/store/counts.rs
OPTIONAL_COUNT_KEYS = ("budget_shown", "claims_told", "note_limit", "turn_cap")   # the same struct's later keys: a binary pinned before them does not print them, so they are never required (verify does not compare them)
RUN_END_KEYS = ("goal", "lose", "tick_budget")   # printed after those, and only by a run that has them; a ledger row takes them from the plan


def pinned_bin(exp):
    """The experiment's pinned binary, <experiment dir>/bin/gruesight (the relay's copy; exp.dir is <workspace>/experiments/<game>/<name>, design D14)."""
    return os.path.join(str(exp.dir), "bin", "gruesight")


def resolve_default_bin():
    """Find a default `gruesight` binary: $GRUESIGHT_BIN, $RELAY_SRC_BIN, `gruesight` on PATH, or sibling ../gruesight/target/release/gruesight."""
    for env_key in ("GRUESIGHT_BIN", "RELAY_SRC_BIN"):
        v = os.environ.get(env_key)
        if v:
            return v
    found = shutil.which("gruesight")
    if found:
        return found
    sibling = Path(__file__).resolve().parents[3] / "gruesight" / "target" / "release" / "gruesight"
    return str(sibling)


def resolve_bin(exp):
    """$GRUESIGHT_BIN, else the experiment's pinned binary."""
    return os.environ.get("GRUESIGHT_BIN") or pinned_bin(exp)


def version_info(bin, *, workspace, timeout=60):
    """`<bin> version --json`: returns `{version, core_sha, schema_version, schema_sha}`."""
    try:
        r = subprocess.run([str(bin), "version", "--json"], capture_output=True, text=True, timeout=timeout, env=_env(workspace))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError("version did not run: %s" % e) from e
    if r.returncode != 0:
        raise ExperimentError("version exited %d: %s" % (r.returncode, r.stderr.strip()[:200]))
    try:
        info = json.loads(r.stdout)
    except ValueError as e:
        raise ExperimentError("version printed invalid JSON: %s" % e) from e
    if not isinstance(info, dict) or not {"version", "schema_version", "schema_sha"} <= set(info):
        raise ExperimentError("version JSON is missing required keys: %r" % (info,))
    return info


def config_check(bin, path, *, workspace, timeout=60):
    """`<bin> config check <path> --json`: validates a run config via core and returns `{config_sha256, store}`."""
    try:
        r = subprocess.run([str(bin), "config", "check", str(path), "--json"], capture_output=True, text=True, timeout=timeout, env=_env(workspace))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError("config check %s did not run: %s" % (path, e)) from e
    if r.returncode != 0:
        raise ExperimentError("config check %s exited %d: %s" % (path, r.returncode, r.stderr.strip()[:200]))
    try:
        info = json.loads(r.stdout)
    except ValueError as e:
        raise ExperimentError("config check %s printed invalid JSON: %s" % (path, e)) from e
    if not isinstance(info, dict) or not {"config_sha256", "store"} <= set(info):
        raise ExperimentError("config check %s JSON is missing required keys" % path)
    return info


def checkpoint_run_id(run_dir):
    """The run id in <checkpoint run dir>/run.id (one line, 32 hex). A directory without it is an old run directory: refused, naming `gruesight import`."""
    try:
        with open(os.path.join(run_dir, "run.id")) as f:
            rid = f.read().strip()
    except OSError:
        raise ExperimentError("checkpoint run %s has no run.id: import the old run directory first (`gruesight import`)" % run_dir) from None
    if len(rid) != 32 or rid.strip("0123456789abcdef"):
        raise ExperimentError("checkpoint run %s: run.id is not one line of 32 hex characters" % run_dir)
    return rid


def _env(workspace):
    """The environment of a binary call: the caller's, with GRUESIGHT_WORKSPACE the experiment's own workspace (never whatever the caller's environment happens to hold)."""
    return dict(os.environ, GRUESIGHT_WORKSPACE=str(workspace))


def schema_sha(bin, *, workspace, timeout=60):
    """`<bin> schema-sha`: the sha256 of the schema text the binary was built with (64 hex characters). Raises ExperimentError on anything else."""
    try:
        r = subprocess.run([str(bin), "schema-sha"], capture_output=True, text=True, timeout=timeout, env=_env(workspace))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError("schema-sha did not run: %s" % e) from e
    out = r.stdout.strip()
    if r.returncode != 0 or len(out) != 64 or out.strip("0123456789abcdef"):
        raise ExperimentError("schema-sha exited %d and printed %r" % (r.returncode, out[:80]))
    return out


def run_counts(bin, run_id, *, workspace, timeout=60):
    """The parsed run-counts JSON for a run. Raises ExperimentError on anything but a complete answer."""
    try:
        r = subprocess.run([str(bin), "run-counts", run_id, "--json"], capture_output=True, text=True, timeout=timeout, env=_env(workspace))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError("run-counts %s did not run: %s" % (run_id, e)) from e
    if r.returncode != 0:
        raise ExperimentError("run-counts %s exited %d: %s" % (run_id, r.returncode, r.stderr.strip()[:200]))
    try:
        c = json.loads(r.stdout)
    except ValueError as e:
        raise ExperimentError("run-counts %s printed invalid JSON: %s" % (run_id, e)) from e
    if not isinstance(c, dict) or [k for k in COUNT_KEYS if k not in c]:
        raise ExperimentError("run-counts %s is missing keys: %s" % (run_id, [k for k in COUNT_KEYS if not isinstance(c, dict) or k not in c] or "not an object"))
    return c


def notebook_holds(bin, path, entries, sha256, *, workspace, timeout=60):
    """`<bin> notebook holds FILE --entries N --sha256 S`: whether the database holds the notebook a run started with. Returns None, or why not."""
    try:
        r = subprocess.run([str(bin), "notebook", "holds", str(path), "--entries", str(entries), "--sha256", sha256], capture_output=True, text=True, timeout=timeout, env=_env(workspace))
    except (OSError, subprocess.TimeoutExpired) as e:
        return "notebook holds did not run: %s" % e
    return None if r.returncode == 0 else r.stderr.strip()[:300] or "exit %d" % r.returncode


def workspace_init(bin, workspace, timeout=60):
    """Initialize both `<workspace>/gruesight.db` (via `<bin> workspace init`) and `<workspace>/experiments.db` (via `exp_db.init_db`)."""
    try:
        r = subprocess.run([str(bin), "workspace", "init"], capture_output=True, text=True, timeout=timeout, env=_env(workspace))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError("workspace init did not run: %s" % e) from e
    if r.returncode != 0:
        raise ExperimentError("workspace init exited %d: %s" % (r.returncode, r.stderr.strip()[:200]))
    exp_db.init_db(workspace)


def write_note(bin, run_dir, game, notebook, text, source, env=None, replaces=None, timeout=60):
    """`<bin> save-note --run RUN --game G --notebook NB --source S -- TEXT`, or `replace-note` with the id before the text: the one way the harness writes a note (a note
    method's tools). The binary stamps the note with the run and the `source`; the harness never appends to a notebook file itself. Returns the binary's one line."""
    args = [str(bin), "replace-note" if replaces else "save-note", "--run", str(run_dir), "--game", str(game), "--notebook", str(notebook), "--source", source]
    try:
        r = subprocess.run(args + ["--"] + ([replaces] if replaces else []) + [text], capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError(args[1] + " did not run: %s" % e) from e
    if r.returncode != 0:
        raise ExperimentError(args[1] + " exited %d: %s" % (r.returncode, r.stderr.strip()[:200]))
    return r.stdout.strip()


def recap(bin, run_dir, game, env=None, role="reflect", last_turns=10, timeout=120):
    """`<bin> recap RUN --game G --last-turns N` as GRUESIGHT_ROLE=<role>: the closed run as a player may see it. Returns (exit status, stdout, stderr)."""
    r = _tool(bin, ["recap", str(run_dir), "--game", str(game), "--last-turns", str(last_turns)], dict(env or {}, GRUESIGHT_ROLE=role), timeout)
    return r.returncode, r.stdout, r.stderr


def list_notes(bin, game, run_dir, notebook, env=None, timeout=120):
    """`<bin> list-notes --game G --run RUN --notebook NB`: the notebook as the run reads it. Returns (exit status, stdout)."""
    r = _tool(bin, ["list-notes", "--game", str(game), "--run", str(run_dir), "--notebook", str(notebook)], env, timeout)
    return r.returncode, r.stdout


def _tool(bin, args, env, timeout):
    try:
        return subprocess.run([str(bin), *args], capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError("%s did not run: %s" % (args[0], e)) from e
