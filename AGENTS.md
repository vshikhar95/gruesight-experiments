# AGENTS.md

## Boundary
- This repository (`playtrace-experiments`) owns multi-run study designs, the experiment runner (`scripts/stage_c/`), isolated player wrappers (`players/`), reports (`reports/`), and `$PLAYTRACE_WORKSPACE/experiments.db` (`schema/experiments.sql`).
- Interact with core `playtrace` strictly via its CLI and `--json` outputs (`config check`, `run-counts`, `version`, `workspace init`, `export`, etc.). Never open `playtrace.db` or scrape core Rust source files.

## Tests
- `make test-python` — Python unit/layer suite (`uv run pytest -q -n auto`).
- `make test-relay` — End-to-end relay test against the mock adapter (requires `PLAYTRACE_BIN`).
- `make test-quickstart` — End-to-end scripted quickstart + HTML report generation.

## GitHub
- Start every issue, comment, review, and PR body with `Agent: <tool> / <model>`, and label opened issues/PRs with `agent:claude`, `agent:antigravity`, or `agent:codex`.
- Never auto-merge PRs or change repository settings without asking first.
