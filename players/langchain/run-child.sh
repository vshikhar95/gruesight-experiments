#!/usr/bin/env bash
# Run one LangChain player (play.py: LangChain's agent loop, with `playtrace mcp` as its only tools) and print ONE Claude-shaped result JSON on stdout, always.
# usage: run-child.sh <max-turns> <prompt> --output-format json [--resume <session id>]
# --resume continues the session of the run's player (its transcript in PLAYTRACE_RUN); RUN_MODE=writer is a fresh question with no tools and no run. Both are what a note method
# or probe asks for after a run: they record into PLAYTRACE_RECORD, and exit 1 when the call failed. A player's own launch always exits 0.
# env: PLAYTRACE_BIN, PLAYTRACE_RUN (+ the binding `playtrace mcp` reads: PLAYTRACE_GAME, ROLE, NOTEBOOK, MEMORY_WRITE, ...), PLAYTRACE_MODEL,
#      PLAYTRACE_PROVIDER (openrouter|nvidia|openai-chat|local), PLAYTRACE_BASE_URL (optional), PLAYTRACE_API_KEY_ENV (optional), PLAYTRACE_MAX_COST_USD, PLAYTRACE_MAX_TOKENS (optional), PLAYTRACE_ALLOW_PAID (1 or empty),
#      PLAYTRACE_KEY_ENV=<UPPERCASE_VAR> + PLAYTRACE_KEY_FD=<fd>: the key's value is read from that fd, exported for play.py only, never echoed or logged
#      (an already exported key works for direct use). PLAYTRACE_LANGCHAIN_PYTHON: another interpreter than <repo>/.venv-langchain/bin/python (tests, the start gate).
set -u
[ $# -ge 2 ] || { echo "usage: run-child.sh <max-turns> <prompt> --output-format json" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); TURNS=$1 PROMPT=$2; shift 2
SID=""; while [ $# -gt 0 ]; do case $1 in --resume) SID=${2:-}; [ -n "$SID" ] || { echo "run-child.sh: --resume needs a session id" >&2; exit 2; }; shift;; esac; shift; done
[ -x "${PLAYTRACE_BIN:-}" ] || { echo "run-child.sh: PLAYTRACE_BIN must name the playtrace binary" >&2; exit 2; }
AFTER=""; if [ -n "$SID" ] || [ "${RUN_MODE:-}" = writer ]; then AFTER=1; fi
NEED=PLAYTRACE_RUN; [ "${RUN_MODE:-}" != writer ] || NEED=PLAYTRACE_RECORD
for v in $NEED ${AFTER:+PLAYTRACE_RECORD} PLAYTRACE_MODEL PLAYTRACE_PROVIDER PLAYTRACE_MAX_COST_USD; do
  [ -n "${!v:-}" ] || { echo "run-child.sh: $v is not set" >&2; exit 2; }
done
case $PLAYTRACE_PROVIDER in openrouter | nvidia | openai-chat | local) ;; *) echo "run-child.sh: PLAYTRACE_PROVIDER must be openrouter, nvidia, openai-chat or local" >&2; exit 2 ;; esac
if [ -n "${PLAYTRACE_MAX_TOKENS:-}" ]; then
  [[ $PLAYTRACE_MAX_TOKENS =~ ^[1-9][0-9]*$ ]] || { echo "run-child.sh: PLAYTRACE_MAX_TOKENS must be a positive integer" >&2; exit 2; }
fi
if [ -n "${PLAYTRACE_BASE_URL:-}" ]; then
  URL_HOST=$(python3 -I -c 'import sys; from urllib.parse import urlparse; print(((urlparse(sys.argv[1]).hostname or "").rstrip(".")).lower())' "$PLAYTRACE_BASE_URL")
  case $PLAYTRACE_PROVIDER in
    local)
      case $URL_HOST in localhost | 127.0.0.1 | ::1) ;; *) echo "run-child.sh: provider local requires a loopback base_url (got $URL_HOST)" >&2; exit 2 ;; esac
      ;;
    nvidia)
      [ "$URL_HOST" = integrate.api.nvidia.com ] || { echo "run-child.sh: provider nvidia only allows integrate.api.nvidia.com (use openai-chat for other hosts)" >&2; exit 2; }
      ;;
  esac
fi
if [ "$PLAYTRACE_PROVIDER" = local ] && { [ -n "${PLAYTRACE_API_KEY_ENV:-}" ] || [ -n "${PLAYTRACE_KEY_FD:-}" ]; }; then
  echo "run-child.sh: provider local does not accept api_key_env (use openai-chat for authenticated endpoints)" >&2; exit 2
fi
PYBIN=${PLAYTRACE_LANGCHAIN_PYTHON:-$HERE/../../.venv-langchain/bin/python}
[ -x "$PYBIN" ] || { echo "run-child.sh: no $PYBIN: run \`make langchain\` once in the repository" >&2; exit 2; }
safe_key_env() {
  local n=${1:-}
  case $n in
    "" | PATH | HOME | USER | LOGNAME | SHELL | TMPDIR | TERM | IFS | ENV | BASH_ENV | LD_* | DYLD_* | PYTHON* | PLAYTRACE_*) return 1 ;;
  esac
  [[ $n =~ ^[A-Z_][A-Z0-9_]{0,63}$ ]]
}
API_KEY_ENV=${PLAYTRACE_API_KEY_ENV:-}
if [ -n "$API_KEY_ENV" ] && ! safe_key_env "$API_KEY_ENV"; then
  echo "run-child.sh: PLAYTRACE_API_KEY_ENV is not a safe uppercase key variable name" >&2; exit 2
fi
if [ -n "${PLAYTRACE_KEY_FD:-}" ]; then   # the relay hands the key on an inherited fd, never in an argv
  case $PLAYTRACE_KEY_FD in [0-9] | [0-9][0-9]) ;; *) echo "run-child.sh: PLAYTRACE_KEY_FD must be a small number" >&2; exit 2 ;; esac
  safe_key_env "${PLAYTRACE_KEY_ENV:-}" || { echo "run-child.sh: PLAYTRACE_KEY_ENV is not a safe uppercase key variable name" >&2; exit 2; }
  KEYVAL=""; eval "IFS= read -r KEYVAL <&$PLAYTRACE_KEY_FD" 2> /dev/null; eval "exec $PLAYTRACE_KEY_FD<&-"   # no trailing newline: read fails at EOF but the variable is set
  [ -n "$KEYVAL" ] || { echo "run-child.sh: the key on fd $PLAYTRACE_KEY_FD is empty" >&2; exit 2; }
  [ -n "$API_KEY_ENV" ] || API_KEY_ENV=$PLAYTRACE_KEY_ENV
  export "$PLAYTRACE_KEY_ENV=$KEYVAL"; unset KEYVAL PLAYTRACE_KEY_FD PLAYTRACE_KEY_ENV
fi
if [ "${RUN_MODE:-}" = writer ]; then unset PLAYTRACE_RUN; else RUN=$(cd "$PLAYTRACE_RUN" && pwd -P) || exit 2; export PLAYTRACE_RUN=$RUN; fi
if [ -n "$AFTER" ]; then mkdir -p "$PLAYTRACE_RECORD" || exit 2; ERR=$PLAYTRACE_RECORD/play.err; else unset PLAYTRACE_RECORD; mkdir -p "$RUN/cycle"; ERR=$RUN/cycle/play.err; fi
MAX_COST=$PLAYTRACE_MAX_COST_USD
[ "$PLAYTRACE_PROVIDER" = openai-chat ] && [ -n "${PLAYTRACE_MAX_TOKENS:-}" ] && MAX_COST=0
ARGS=(--provider "$PLAYTRACE_PROVIDER" --model "$PLAYTRACE_MODEL" --max-turns "$TURNS" --max-cost-usd "$MAX_COST")
[ -z "${PLAYTRACE_MAX_TOKENS:-}" ] || ARGS+=(--max-tokens "$PLAYTRACE_MAX_TOKENS")
[ -z "${PLAYTRACE_BASE_URL:-}" ] || ARGS+=(--base-url "$PLAYTRACE_BASE_URL")
[ -z "$API_KEY_ENV" ] || ARGS+=(--api-key-env "$API_KEY_ENV")
[ "${PLAYTRACE_ALLOW_PAID:-}" != 1 ] || ARGS+=(--allow-paid)
[ -z "$SID" ] || ARGS+=(--resume "$SID")
[ "${RUN_MODE:-}" != writer ] || ARGS+=(--ask)
# -I: no PYTHON* variable, no user site and no current folder on the import path. LangChain's tracing service (LangSmith) stays off whatever the caller has set.
OUT=$(LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false "$PYBIN" -I "$HERE/play.py" "${ARGS[@]}" --prompt "$PROMPT" 2>> "$ERR")
case $OUT in
  '{'*) printf '%s\n' "$OUT" ;;
  *) echo '{"type": "result", "subtype": "error_during_execution", "total_cost_usd": null, "num_turns": 0, "stop_reason": null, "is_error": true}' ;;   # play.py died before its result
esac
[ -z "$AFTER" ] || case $OUT in *'"is_error": false'*) ;; *) exit 1 ;; esac
exit 0
