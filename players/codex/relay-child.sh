#!/usr/bin/env bash
# The relay's launcher contract for a Codex player: `relay-child.sh <max-turns> <prompt> --output-format json` (max-turns and extra args are ignored:
# Codex has no turn cap, so PLAYTRACE_WALL_SECS bounds the session). It runs run-child.sh into $PLAYTRACE_RUN/cycle/codex under that wall-clock limit
# (the whole process group is killed) and prints ONE Claude-shaped result JSON, always. A play's launch exits 0.
# After the run (a note method, a probe): `--resume <session id>` continues the player's session, RUN_MODE=writer asks a fresh question. Both record into PLAYTRACE_RECORD
# (<run>/cycle/note or probe) and exit 1 when the call failed. Env: run-child.sh's (PLAYTRACE_BIN, ROLE, RUN, GAME, ...), PLAYTRACE_MODEL, PLAYTRACE_WALL_SECS.
set -u
[ $# -ge 2 ] || { echo "usage: relay-child.sh <max-turns> <prompt> --output-format json" >&2; exit 2; }
PROMPT=$2; shift 2
AFTER=(); while [ $# -gt 0 ]; do case $1 in --resume) [ -n "${2:-}" ] || { echo "relay-child.sh: --resume needs a session id" >&2; exit 2; }; AFTER=(--resume "$2"); shift;; esac; shift; done
NEED=PLAYTRACE_RUN; if [ "${RUN_MODE:-}" = writer ]; then AFTER=(--ask) NEED=PLAYTRACE_RECORD; elif [ ${#AFTER[@]} -gt 0 ]; then NEED="PLAYTRACE_RUN PLAYTRACE_RECORD"; fi
for v in $NEED PLAYTRACE_MODEL PLAYTRACE_WALL_SECS; do [ -n "${!v:-}" ] || { echo "relay-child.sh: $v is not set" >&2; exit 2; }; done
case $PLAYTRACE_WALL_SECS in '' | *[!0-9]* | 0) echo "relay-child.sh: PLAYTRACE_WALL_SECS must be a positive integer" >&2; exit 2 ;; esac
exec python3 -I "$(cd "$(dirname "$0")" && pwd)/relay_child.py" "$PROMPT" ${AFTER[@]+"${AFTER[@]}"}   # bash 3.2 calls an empty array unset
