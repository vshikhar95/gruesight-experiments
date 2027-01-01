# Gruesight experiments test and workflow targets.
# Set GRUESIGHT_BIN to the `gruesight` binary (default: `gruesight` on PATH, else ../gruesight/target/release/gruesight).
UV ?= uv
VENV_PY := $(CURDIR)/.venv/bin/python
GRUESIGHT_BIN ?= $(shell command -v gruesight 2>/dev/null || echo $(abspath $(CURDIR)/../gruesight/target/release/gruesight))

.PHONY: test test-python test-relay test-quickstart test-mlflow langchain test-langchain mlflow-ui venv

test:
	$(MAKE) test-python && $(MAKE) test-relay

test-python:
	GRUESIGHT_BIN="$(GRUESIGHT_BIN)" $(UV) run pytest -q -n auto

JOBS ?= 4
test-relay:
	$(UV) sync
	RELAY_SRC_BIN="$(GRUESIGHT_BIN)" PY=$(VENV_PY) JOBS=$(JOBS) scripts/stage_c/test_relay.sh

test-quickstart:
	$(UV) sync
	GRUESIGHT_BIN="$(GRUESIGHT_BIN)" RELAY_SRC_BIN="$(GRUESIGHT_BIN)" PY=$(VENV_PY) experiments/quickstart/quickstart.sh

test-mlflow:
	$(UV) run --group mlflow pytest -q scripts/test_mlflow_export.py

langchain:
	UV_PROJECT_ENVIRONMENT=$(CURDIR)/.venv-langchain $(UV) sync --locked --project players/langchain

test-langchain: langchain
	$(UV) run pytest -q -n auto players/langchain

MLFLOW_PORT ?= 5001
mlflow-ui:
	@test -n "$(GRUESIGHT_WORKSPACE)" || { echo "set GRUESIGHT_WORKSPACE" >&2; exit 2; }
	MLFLOW_DISABLE_TELEMETRY=true DO_NOT_TRACK=true MLFLOW_MODEL_CATALOG_URI= MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false \
	  $(UV) run --group mlflow mlflow ui --backend-store-uri "sqlite:///$(abspath $(GRUESIGHT_WORKSPACE))/mlflow.db" --host 127.0.0.1 --port $(MLFLOW_PORT)

venv:
	$(UV) sync
