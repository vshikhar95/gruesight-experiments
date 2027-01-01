#!/usr/bin/env bash
# Run one LangChain player (play.py: LangChain's agent loop, with `gruesight mcp` as its only tools) and print ONE Claude-shaped result JSON on stdout, always.
# usage: run-child.sh <max-turns> <prompt> --output-format json [--resume <session id>]
# --resume continues the session of the run's player (its transcript in GRUESIGHT_RUN); RUN_MODE=writer is a fresh question with no tools and no run. Both are what a note method
# or probe asks for after a run: they record into GRUESIGHT_RECORD, and exit 1 when the call failed. A player's own launch always exits 0.
# env: GRUESIGHT_BIN, GRUESIGHT_RUN (+ the binding `gruesight mcp` reads: GRUESIGHT_GAME, ROLE, NOTEBOOK, MEMORY_WRITE, ...), GRUESIGHT_MODEL,
#      GRUESIGHT_PROVIDER (openrouter|nvidia|openai-chat|local), GRUESIGHT_BASE_URL (optional), GRUESIGHT_API_KEY_ENV (optional), GRUESIGHT_MAX_COST_USD, GRUESIGHT_MAX_TOKENS (optional), GRUESIGHT_ALLOW_PAID (1 or empty),
#      GRUESIGHT_KEY_ENV=<UPPERCASE_VAR> + GRUESIGHT_KEY_FD=<fd>: the key's value is read from that fd, exported for play.py only, never echoed or logged
#      (an already exported key works for direct use). GRUESIGHT_LANGCHAIN_PYTHON: another interpreter than <repo>/.venv-langchain/bin/python (tests, the start gate).
set -u
[ $# -ge 2 ] || { echo "usage: run-child.sh <max-turns> <prompt> --output-format json" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); TURNS=$1 PROMPT=$2; shift 2
SID=""; while [ $# -gt 0 ]; do case $1 in --resume) SID=${2:-}; [ -n "$SID" ] || { echo "run-child.sh: --resume needs a session id" >&2; exit 2; }; shift;; esac; shift; done
[ -x "${GRUESIGHT_BIN:-}" ] || { echo "run-child.sh: GRUESIGHT_BIN must name the gruesight binary" >&2; exit 2; }
AFTER=""; if [ -n "$SID" ] || [ "${RUN_MODE:-}" = writer ]; then AFTER=1; fi
NEED=GRUESIGHT_RUN; [ "${RUN_MODE:-}" != writer ] || NEED=GRUESIGHT_RECORD
for v in $NEED ${AFTER:+GRUESIGHT_RECORD} GRUESIGHT_MODEL GRUESIGHT_PROVIDER GRUESIGHT_MAX_COST_USD; do
  [ -n "${!v:-}" ] || { echo "run-child.sh: $v is not set" >&2; exit 2; }
done
case $GRUESIGHT_PROVIDER in openrouter | nvidia | openai-chat | local) ;; *) echo "run-child.sh: GRUESIGHT_PROVIDER must be openrouter, nvidia, openai-chat or local" >&2; exit 2 ;; esac
if [ -n "${GRUESIGHT_MAX_TOKENS:-}" ]; then
  [[ $GRUESIGHT_MAX_TOKENS =~ ^[1-9][0-9]*$ ]] || { echo "run-child.sh: GRUESIGHT_MAX_TOKENS must be a positive integer" >&2; exit 2; }
fi
if [ -n "${GRUESIGHT_BASE_URL:-}" ]; then
  URL_HOST=$(python3 -I -c 'import sys; from urllib.parse import urlparse; print(((urlparse(sys.argv[1]).hostname or "").rstrip(".")).lower())' "$GRUESIGHT_BASE_URL")
  case $GRUESIGHT_PROVIDER in
    local)
      case $URL_HOST in localhost | 127.0.0.1 | ::1) ;; *) echo "run-child.sh: provider local requires a loopback base_url (got $URL_HOST)" >&2; exit 2 ;; esac
      ;;
    nvidia)
      [ "$URL_HOST" = integrate.api.nvidia.com ] || { echo "run-child.sh: provider nvidia only allows integrate.api.nvidia.com (use openai-chat for other hosts)" >&2; exit 2; }
      ;;
  esac
fi
if [ "$GRUESIGHT_PROVIDER" = local ] && { [ -n "${GRUESIGHT_API_KEY_ENV:-}" ] || [ -n "${GRUESIGHT_KEY_FD:-}" ]; }; then
  echo "run-child.sh: provider local does not accept api_key_env (use openai-chat for authenticated endpoints)" >&2; exit 2
fi
PYBIN=${GRUESIGHT_LANGCHAIN_PYTHON:-$HERE/../../.venv-langchain/bin/python}
[ -x "$PYBIN" ] || { echo "run-child.sh: no $PYBIN: run \`make langchain\` once in the repository" >&2; exit 2; }
safe_key_env() {
  local n=${1:-}
  case $n in
    "" | PATH | HOME | USER | LOGNAME | SHELL | TMPDIR | TERM | IFS | ENV | BASH_ENV | LD_* | DYLD_* | PYTHON* | GRUESIGHT_*) return 1 ;;
  esac
  [[ $n =~ ^[A-Z_][A-Z0-9_]{0,63}$ ]]
}
API_KEY_ENV=${GRUESIGHT_API_KEY_ENV:-}
if [ -n "$API_KEY_ENV" ] && ! safe_key_env "$API_KEY_ENV"; then
  echo "run-child.sh: GRUESIGHT_API_KEY_ENV is not a safe uppercase key variable name" >&2; exit 2
fi
if [ -n "${GRUESIGHT_KEY_FD:-}" ]; then   # the relay hands the key on an inherited fd, never in an argv
  case $GRUESIGHT_KEY_FD in [0-9] | [0-9][0-9]) ;; *) echo "run-child.sh: GRUESIGHT_KEY_FD must be a small number" >&2; exit 2 ;; esac
  safe_key_env "${GRUESIGHT_KEY_ENV:-}" || { echo "run-child.sh: GRUESIGHT_KEY_ENV is not a safe uppercase key variable name" >&2; exit 2; }
  KEYVAL=""; eval "IFS= read -r KEYVAL <&$GRUESIGHT_KEY_FD" 2> /dev/null; eval "exec $GRUESIGHT_KEY_FD<&-"   # no trailing newline: read fails at EOF but the variable is set
  [ -n "$KEYVAL" ] || { echo "run-child.sh: the key on fd $GRUESIGHT_KEY_FD is empty" >&2; exit 2; }
  [ -n "$API_KEY_ENV" ] || API_KEY_ENV=$GRUESIGHT_KEY_ENV
  export "$GRUESIGHT_KEY_ENV=$KEYVAL"; unset KEYVAL GRUESIGHT_KEY_FD GRUESIGHT_KEY_ENV
fi
if [ "${RUN_MODE:-}" = writer ]; then unset GRUESIGHT_RUN; else RUN=$(cd "$GRUESIGHT_RUN" && pwd -P) || exit 2; export GRUESIGHT_RUN=$RUN; fi
if [ -n "$AFTER" ]; then mkdir -p "$GRUESIGHT_RECORD" || exit 2; ERR=$GRUESIGHT_RECORD/play.err; else unset GRUESIGHT_RECORD; mkdir -p "$RUN/cycle"; ERR=$RUN/cycle/play.err; fi
ARGS=(--provider "$GRUESIGHT_PROVIDER" --model "$GRUESIGHT_MODEL" --max-turns "$TURNS" --max-cost-usd "$GRUESIGHT_MAX_COST_USD")
# openai-chat with a token cap: a reply with no cost does not stop play, and the dollar cap still holds for what is reported
[ "$GRUESIGHT_PROVIDER" != openai-chat ] || [ -z "${GRUESIGHT_MAX_TOKENS:-}" ] || ARGS+=(--allow-unknown-cost)
[ -z "${GRUESIGHT_MAX_TOKENS:-}" ] || ARGS+=(--max-tokens "$GRUESIGHT_MAX_TOKENS")
[ -z "${GRUESIGHT_BASE_URL:-}" ] || ARGS+=(--base-url "$GRUESIGHT_BASE_URL")
[ -z "$API_KEY_ENV" ] || ARGS+=(--api-key-env "$API_KEY_ENV")
[ "${GRUESIGHT_ALLOW_PAID:-}" != 1 ] || ARGS+=(--allow-paid)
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
