# playtrace-experiments

Multi-run study runner, isolated player launchers, preregistered study designs, and published reports built on top of [`playtrace`](https://github.com/vshikhar95/playtrace).

## Architecture & boundary

- **`playtrace` (core binary):** single-run engine, deterministic replay, adapters, and `$PLAYTRACE_WORKSPACE/playtrace.db`.
- **`playtrace-experiments` (this repo):** multi-run manifests, freezing/gating, rehearsal, relay orchestration, isolated player wrappers (`players/`), note methods (`note-methods/`), visual study comparison reports (`scripts/study_report.py`), and `$PLAYTRACE_WORKSPACE/experiments.db` (schema in `schema/experiments.sql`).
- Both repos communicate strictly over the `playtrace` CLI+JSON seam (`config check --json`, `run-counts --json`, `version --json`, `workspace init`, `notebook holds`, `recap`, `save-note`/`replace-note`/`list-notes`). `playtrace-experiments` never opens `playtrace.db` directly.

## Quickstart

Install or build `playtrace`, set `PLAYTRACE_BIN` (or put `playtrace` on `PATH`), then run:

```bash
make venv
PLAYTRACE_BIN=/path/to/playtrace experiments/quickstart/quickstart.sh --out /tmp/playtrace-quickstart
```

This runs a 3-run toy study through the full pipeline (checkpoint, manifest, freeze/gate, relay, notebook, ledger, seal) and writes a self-contained HTML comparison report under `/tmp/playtrace-quickstart/view/index.html`.

## Migrating an existing pre-split workspace

If you have sealed experiments in an older `$PLAYTRACE_WORKSPACE/playtrace.db` (from `playtrace` tag `pre-split`):

```bash
uv run python scripts/migrate_experiments_db.py --workspace "$PLAYTRACE_WORKSPACE"
```

This copies `experiments`, `experiment_runs`, and `seal_events` into `$PLAYTRACE_WORKSPACE/experiments.db`, verifies every row count and sealed `records_sha256`, and leaves `playtrace.db` untouched.

## Visual study & model comparison report

Generate a self-contained HTML report comparing arms, models, completion rates, steps/ticks/deaths, costs, and per-run rows:

```bash
uv run python scripts/study_report.py "$PLAYTRACE_WORKSPACE/experiments/<game>/<name>" --out /tmp/report
```

## Layout

- `schema/experiments.sql` — SQLite schema and immutability triggers for `experiments.db`.
- `scripts/stage_c/` — Manifest loader, planner, freeze/gate, rehearsal, relay, ledger, verifier, and sealer.
- `scripts/study_report.py` — Standalone visual HTML comparison report generator.
- `scripts/migrate_experiments_db.py` — Verified one-time migration from `playtrace.db` → `experiments.db`.
- `scripts/mlflow_export.py` — Optional local MLflow exporter.
- `players/` — Isolated launchers for Claude Code (`claude-mcp`), Codex (`codex`), LangChain (`langchain`), and `playtrace play` (`tool-loop`).
- `note-methods/`, `experiments/`, `reports/`, `lexicons/`, `otel/`, `docs/` — Study designs, artifacts, and reports.
