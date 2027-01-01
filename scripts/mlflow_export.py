#!/usr/bin/env python3
"""MLflow exporter (design D10 with disputes 2 and 12): a one-way, disposable search index over SEALED experiments.

usage: mlflow_export.py RECORDS_JSONL --store sqlite:////absolute/path/mlflow.db
       (needs GRUESIGHT_WORKSPACE; run with `uv run --group mlflow python scripts/mlflow_export.py ...`)

Reads two things: the export file (`experiment.py export` writes it) and the experiment's last `seal_events` row. It refuses
unless that row is a seal of exactly these bytes. Only the fields listed below are sent, never text. Nothing reads MLflow back.
One MLflow experiment per experiment ID, one MLflow run per ledger row. To rebuild: delete the store file and export again.

It lives outside scripts/stage_c on purpose: a freeze pins every file there, and this one changes no run."""
import argparse, hashlib, json, os, sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "stage_c"))
import exp_db, exp_export, exp_ledger
from exp_db import ExperimentError

# MLflow phones home by default (anonymous usage data, and a model price list from GitHub). Set at import of this file, so it
# is in force before anything imports mlflow. `make mlflow-ui` sets the same for the server.
os.environ.update(MLFLOW_DISABLE_TELEMETRY="true", DO_NOT_TRACK="true", MLFLOW_MODEL_CATALOG_URI="", MLFLOW_DISABLE_AGENT_HINT="1")

# Allowlists: a ledger field not named here is not sent (note_failure, note_ids and prompts never are).
PARAMS = ("idx", "arm", "role", "chain", "seq", "checkpoint", "step_budget", "config_sha256", "model", "note_model", "note_method", "probe", "transport",
          "connector", "provider", "player_model", "cost_basis", "preset",   # who played (`connector` is claude-cli when the row has none: a row of before the player tables)
          "budget_shown", "claims_told", "note_limit", "turn_cap", "step_deadline_secs", "rebuild_secs", "continue_until_budget", "max_resumes", "told_placement", "why", "history_steps", "goal", "goal_text", "lose", "tick_budget")   # the run's effective settings
TAGS = ("run_id", "chain_try", "replaces", "status", "end_reason", "step_grain", "exploratory", "note_ok", "probe_ok", "freeze_sha", "manifest_sha256",
        "binary_sha256", "launcher_sha256", "surface_sha256", "prompt_sha256", "run_sha256", "note_method_sha256", "run_config_sha256")
METRICS = ("steps", "ticks", "deaths", "first_death_step", "notes_written", "leak_hits", "cost", "note_cost", "probe_cost", "tokens_in", "tokens_out")   # a cost_basis of `subscription` means the cost of 0 is not money spent
MAX_TEXT = 200   # every field above is an id, a sha or a short name; anything longer is text, and text is never sent


def _ms(stamp):
    return None if stamp is None else int(datetime.fromisoformat(stamp).timestamp() * 1000)


def parse(data):
    """(experiments row, ledger rows) from the bytes of records.jsonl."""
    try:
        lines = [json.loads(x) for x in data.split(b"\n") if x]   # not splitlines(): free text may hold U+2028
        if lines[0] != {"table": "export", "row": {"format": exp_ledger.EXPORT_FORMAT}}:
            raise ValueError("unknown export format")
        (exp_row,) = [x["row"] for x in lines if x["table"] == "experiments"]
        exp_row["id"].split("/")
        return exp_row, [x["row"] for x in lines if x["table"] == "experiment_runs"]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        raise ExperimentError("not a records.jsonl export: %s" % e) from e


def check_seal(workspace, exp_id, sha):
    """The one database read: the experiment's last seal event must be a seal of these bytes."""
    c = exp_db.connect(workspace, readonly=True)
    try:
        last = c.execute("SELECT event, records_sha256 FROM seal_events WHERE experiment=? ORDER BY n DESC LIMIT 1", (exp_id,)).fetchone()
    finally:
        c.close()
    if last is None or last[0] != "seal":
        raise ExperimentError("experiment %s is not sealed" % exp_id)
    if last[1] != sha:
        raise ExperimentError("experiment %s: the file's sha %s differs from the seal's %s: run `experiment.py export` again" % (exp_id, sha, last[1]))


def _run(r, common, game):
    nb = r.get("nb_read") or {}
    episodes = r.get("episodes")
    metrics = [(k, r[k], 0) for k in METRICS if r.get(k) is not None]
    if episodes is not None:
        metrics.append(("episodes", len(episodes), 0))
    if nb.get("entries") is not None:
        metrics.append(("nb_read_entries", nb["entries"], 0))
    for n, e in enumerate(episodes or [], 1):   # step = episode number
        metrics += [("episode_steps", e.get("steps"), n), ("episode_ticks", e.get("ticks"), n), ("episode_death", int(e.get("outcome") == "death"), n)]
    run = {"name": "%s-%s-%s" % (r["arm"], r["role"], r["idx"]), "start": _ms(r.get("wall_start")), "end": _ms(r.get("wall_end")),
           "params": {"game": game, "connector": "claude-cli", **{k: r[k] for k in PARAMS if r.get(k) is not None}},
           "tags": {**common, **{k: r[k] for k in TAGS if r.get(k) is not None}, **({"nb_read_sha256": nb["sha256"]} if nb.get("sha256") else {})},
           "metrics": [m for m in metrics if m[1] is not None]}
    if not all(isinstance(v, (int, float)) for _, v, _ in run["metrics"]):
        raise ValueError("a count that is not a number")
    return run


def payload(exp_row, rows, sha):
    """(experiment tags, runs) exactly as they will be sent. Pure; refuses, before anything is written, any value that is not a number or a string
    of at most MAX_TEXT characters (the ledger does not check what is inside `nb_read` or `episodes`)."""
    exp_id = exp_row["id"]
    common = {"experiment": exp_id, "records_sha256": sha, "mlflow.source.git.commit": exp_row["git_commit"]}
    tags = {"gruesight.experiment": exp_id, "export_format": exp_ledger.EXPORT_FORMAT, **{k: exp_row[k] for k in ("freeze_sha", "manifest_sha256", "plan_sha256", "git_commit", "schema_version")}}
    try:
        runs = [_run(r, common, exp_id.split("/")[0]) for r in rows]
    except (ValueError, TypeError, AttributeError, KeyError) as e:
        raise ExperimentError("a ledger row cannot be exported: %s" % e) from e
    tags = {k: v for k, v in tags.items() if v is not None}
    for where in [tags] + [d for run in runs for d in (run["params"], run["tags"], {"run name": run["name"]})]:
        for k, v in where.items():
            if not isinstance(v, (str, int, float)) or len(str(v)) > MAX_TEXT:
                raise ExperimentError("refusing to send %r: not a number, an id or a short name" % k)
    return tags, runs


def store_file(store):
    """The SQLite file behind --store. Only a local SQLite store is accepted: nothing is ever sent to a server."""
    prefix = "sqlite:///"
    if not store.startswith(prefix) or not store[len(prefix):]:
        raise ExperimentError("--store must be sqlite:///<file> (a local file), not %r" % store)
    path = Path(os.path.realpath(store[len(prefix):]))
    if set("%?#") & set(str(path)):   # SQLAlchemy would decode or cut these, and open a file other than the one checked here
        raise ExperimentError("--store path must not contain %%, ? or #: %s" % path)
    if path.name.casefold() in {exp_db.DB_FILE, "gruesight.db", "playtrace.db"}:   # casefold: macOS volumes ignore case
        raise ExperimentError("--store names the workspace database itself (%s): MLflow would write its own tables into it" % path)
    root = exp_export._git_root(path.parent)
    if root:
        raise ExperimentError("refusing to put the MLflow store inside the git work tree %s" % root)
    return path


def write(path, exp_id, sha, tags, runs):
    """Log to the SQLite store at `path`. False when these exact records are already there."""
    try:
        from mlflow import MlflowClient
        from mlflow.entities import Metric, Param, RunTag
    except ImportError as e:
        raise ExperimentError("MLflow is not installed: run with `uv run --group mlflow python scripts/mlflow_export.py ...` (%s)" % e) from e
    client = MlflowClient(tracking_uri="sqlite:///%s" % path)
    old = client.get_experiment_by_name(exp_id)
    if old:
        if old.lifecycle_stage == "active" and old.tags.get("records_sha256") == sha:
            return False
        raise ExperimentError("%s already holds %s from other records, or a half-finished export: delete that file and export every experiment again" % (path, exp_id))
    eid = client.create_experiment(exp_id, artifact_location=(path.parent / "mlflow-artifacts").as_uri())   # else ./mlruns under the current directory
    for r in runs:
        run_id = client.create_run(eid, start_time=r["start"], run_name=r["name"]).info.run_id
        client.log_batch(run_id, metrics=[Metric(k, float(v), r["start"] or 0, step) for k, v, step in r["metrics"]],
                         params=[Param(k, str(v)) for k, v in r["params"].items()], tags=[RunTag(k, str(v)) for k, v in r["tags"].items()])
        client.set_terminated(run_id, end_time=r["end"])
    for k, v in tags.items():
        client.set_experiment_tag(eid, k, str(v))
    client.set_experiment_tag(eid, "records_sha256", sha)   # last: it marks the export complete
    return True


def export(records, store, workspace=None):
    """(experiment id, sha, number of runs, whether anything was written)."""
    path = store_file(store)
    try:
        data = Path(records).read_bytes()
    except OSError as e:
        raise ExperimentError("cannot read %s: %s (write it with `experiment.py export MANIFEST`)" % (records, e)) from e
    sha = hashlib.sha256(data).hexdigest()
    exp_row, rows = parse(data)
    check_seal(exp_db.workspace() if workspace is None else workspace, exp_row["id"], sha)
    tags, runs = payload(exp_row, rows, sha)
    return exp_row["id"], sha, len(runs), write(path, exp_row["id"], sha, tags, runs)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("records", help="<workspace>/experiments/<game>/<name>/records.jsonl")
    p.add_argument("--store", required=True, help="sqlite:////absolute/path/mlflow.db")
    a = p.parse_args(argv)
    try:
        exp_id, sha, n, written = export(a.records, a.store)
    except ExperimentError as e:
        print("mlflow_export: %s" % e, file=sys.stderr)
        return 2
    print("%s %s: %d runs (records_sha256 %s)" % ("exported" if written else "already there:", exp_id, n, sha))
    return 0


if __name__ == "__main__":
    sys.exit(main())
