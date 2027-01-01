#!/usr/bin/env bash
# The plumbing run of a real manifest: derives its `plumbing = true` twin, runs the twin through the real relay on the mock game with a stub player, and writes
# plumbing.json beside MANIFEST (the freeze needs it). No real model is called and nothing is written but that record. Everything is in exp_plumbing.py.
# usage: plumbing_run.sh [--keep] MANIFEST     (--keep leaves the scratch workspace and repository copy and prints where)
# env: RELAY_SRC_BIN (the binary; default target/release/gruesight: its sha must start with the manifest's binary_pin) PY (default <repo>/.venv/bin/python, made by `make venv`)
# exit: 0 the record is written; 1 a step failed (the reason and the end of its output are printed); 2 usage, an unusable manifest or interpreter
set -u
HERE=$(cd "$(dirname "$0")/../.." && pwd)
if [ -z "${PY:-}" ]; then if [ -x "$HERE/.venv/bin/python" ]; then PY=$HERE/.venv/bin/python; else echo "plumbing: no .venv and PY is unset (run 'make venv', or set PY to a Python 3.11+ with pytest)" >&2; exit 2; fi; fi
"$PY" -m pytest --version > /dev/null 2>&1 || { echo "plumbing: PY=$PY has no pytest (make venv, or set PY to a Python with pytest and SQLite 3.51.3 or newer)" >&2; exit 2; }
exec "$PY" -I "$HERE/scripts/stage_c/exp_plumbing.py" "$@"
