# AGENTS.md

## Boundary
- This repository (`gruesight-experiments`) owns multi-run study designs, the experiment runner (`scripts/stage_c/`), isolated player launchers (`players/`), published reports (`reports/`), and `$GRUESIGHT_WORKSPACE/experiments.db` (`schema/experiments.sql`).
- Interact with core `gruesight` strictly through its CLI and `--json` outputs (`config check`, `run-counts`, `version`, `workspace init`, `export`, etc.). Never open `gruesight.db` directly or scrape core Rust source files.

## Scientific integrity & immutability
- Do not edit published study artifacts (`reports/*/`), committed preregistrations (`docs/*-prereg.md`), or committed freeze/rehearsal/plumbing records (`freeze.json`, `rehearsal.json`, `plumbing.json`) unless explicitly asked to publish a dated erratum or correction.
- Keep `schema/experiments.sql` append-only and seal-immutability triggers intact.
- Never commit game assets, API keys, or local workspaces.

## Tests
- `make test-python` — Python unit/layer suite (`uv run pytest -q -n auto`).
- `make test-langchain` — LangChain player suite against a scripted mock server (`players/langchain/`, requires `make langchain`).
- `make test-relay` — End-to-end relay test against the mock adapter (requires `GRUESIGHT_BIN`).
- `make test-quickstart` — End-to-end scripted quickstart + HTML comparison report.
- `make test-mlflow` — Optional MLflow exporter suite (`uv run --group mlflow`).

## GitHub
- **PR-only:** Never push directly to `main`. Always work on a branch and open a pull request.
- Start every issue, comment, review, and PR body with `Agent: <tool> / <model>` (checked by `scripts/agent_post_check.py`), and label opened issues/PRs with `agent:claude`, `agent:antigravity`, or `agent:codex`.
- **Approval:** Nothing an agent writes is owner approval (agents post as the owner's account). Never auto-merge PRs or change repository settings without asking first.
- Check open Issues before starting non-trivial work; update an existing Issue rather than opening a duplicate, and link PRs to their Issue (`Closes #N` / `Refs #N`). Small typo or hotfix PRs don't need an Issue.
