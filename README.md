# gruesight-experiments

Multi-run study runner, isolated player launchers, preregistered study designs, and published reports built on top of [`gruesight`](https://github.com/vshikhar95/gruesight).

## Architecture & boundary

- **`gruesight` (core binary):** single-run engine, deterministic replay, adapters, and `$GRUESIGHT_WORKSPACE/gruesight.db`.
- **`gruesight-experiments` (this repo):** multi-run manifests, freezing/gating, rehearsal, relay orchestration, isolated player wrappers (`players/`), note methods (`note-methods/`), visual study comparison reports (`scripts/study_report.py`), and `$GRUESIGHT_WORKSPACE/experiments.db` (schema in `schema/experiments.sql`).
- Both repos communicate strictly over the `gruesight` CLI+JSON seam (`config check --json`, `run-counts --json`, `version --json`, `workspace init`, `notebook holds`, `recap`, `save-note`/`replace-note`/`list-notes`). `gruesight-experiments` never opens `gruesight.db` directly.

## Quickstart

Install or build `gruesight`, set `GRUESIGHT_BIN` (or put `gruesight` on `PATH`), then run:

```bash
make venv
GRUESIGHT_BIN=/path/to/gruesight experiments/quickstart/quickstart.sh --out /tmp/gruesight-quickstart
```

This runs a 3-run toy study through the full pipeline (checkpoint, manifest, freeze/gate, relay, notebook, ledger, seal) and writes a self-contained HTML comparison report under `/tmp/gruesight-quickstart/view/index.html`.

## Migrating an existing pre-split workspace

If you have sealed experiments in an older `$GRUESIGHT_WORKSPACE/gruesight.db` (from `gruesight` tag `pre-split`):

```bash
uv run python scripts/migrate_experiments_db.py --workspace "$GRUESIGHT_WORKSPACE"
```

This copies `experiments`, `experiment_runs`, and `seal_events` into `$GRUESIGHT_WORKSPACE/experiments.db`, verifies every row count and sealed `records_sha256`, and leaves `gruesight.db` untouched.

## Visual study & model comparison report

Generate a self-contained HTML report comparing arms, models, completion rates, steps/ticks/deaths, costs, and per-run rows:

```bash
uv run python scripts/study_report.py "$GRUESIGHT_WORKSPACE/experiments/<game>/<name>" --out /tmp/report
```

## Layout

- `schema/experiments.sql` — SQLite schema and immutability triggers for `experiments.db`.
- `scripts/stage_c/` — Manifest loader, planner, freeze/gate, rehearsal, relay, ledger, verifier, and sealer.
- `scripts/study_report.py` — Standalone visual HTML comparison report generator.
- `scripts/migrate_experiments_db.py` — Verified one-time migration from `gruesight.db` → `experiments.db`.
- `scripts/mlflow_export.py` — Optional local MLflow exporter.
- `players/` — Isolated launchers for Claude Code (`claude-mcp`), Codex (`codex`), LangChain (`langchain`), and `gruesight play` (`rig`).
- `note-methods/`, `experiments/`, `reports/`, `lexicons/`, `otel/`, `docs/` — Study designs, artifacts, and reports.

## Docs & reports

| Category | Read |
|---|---|
| **Experiment runner & gates** | [docs/experiment-howto.md](docs/experiment-howto.md), [docs/study-gates.md](docs/study-gates.md) |
| **Isolated player launchers** | [players/claude-mcp/README.md](players/claude-mcp/README.md), [players/codex/README.md](players/codex/README.md), [players/langchain/README.md](players/langchain/README.md), [players/rig/README.md](players/rig/README.md) |
| **Published reports** | [reports/README.md](reports/README.md) (Brogue text-vs-screenshot, SDLPoP memory & ceiling studies) |
| **Study designs & pilots** | [docs/memory-ladder.md](docs/memory-ladder.md), [docs/sdlpop-memory-study-prereg.md](docs/sdlpop-memory-study-prereg.md), [docs/sdlpop-pilot-2026-11-28.md](docs/sdlpop-pilot-2026-11-28.md), [docs/notes-probe-2026-11-28.md](docs/notes-probe-2026-11-28.md), [docs/sdlpop-level-map.md](docs/sdlpop-level-map.md) |
| **Contributing & AI-authored policy** | [CONTRIBUTING.md](CONTRIBUTING.md) |

## Development & tests

```bash
make venv             # create .venv via uv
make test-python      # pytest unit & experiment-layer suite
make test-langchain   # LangChain player tests (builds .venv-langchain)
make test-relay       # end-to-end relay suite against mock adapter (set GRUESIGHT_BIN)
make test-quickstart  # end-to-end quickstart + HTML report
make test-mlflow      # optional MLflow exporter tests
```
