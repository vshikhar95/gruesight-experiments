#!/usr/bin/env bash
# Run one built-in Rig player (`playtrace play`) and print ONE Claude-shaped result JSON on stdout, whatever happens to play.
# usage: run-child.sh <max-turns> <prompt> --output-format json [--resume <session id>]      (other args after the prompt are ignored)
# --resume continues the session of the run's player (its transcript in PLAYTRACE_RUN); RUN_MODE=writer is a fresh question with no tools and no run. Both are what a note method
# or probe asks for after a run: they record into PLAYTRACE_RECORD (<run>/cycle/note or probe), and exit 1 when the call failed. A player's own launch always exits 0.
# env: PLAYTRACE_BIN, PLAYTRACE_RUN (+ the binding play reads itself: PLAYTRACE_GAME, ROLE, NOTEBOOK, MEMORY_WRITE, ...), PLAYTRACE_MODEL,
#      PLAYTRACE_PROVIDER (openrouter|nvidia|openai-chat|local), PLAYTRACE_BASE_URL (optional), PLAYTRACE_MAX_COST_USD, PLAYTRACE_ALLOW_PAID (1 or empty),
#      PLAYTRACE_API_KEY_ENV (optional uppercase env var name), PLAYTRACE_MAX_TOKENS (optional positive int; for openai-chat switches from dollar cap to token cap),
#      PLAYTRACE_KEY_ENV=<UPPERCASE_VAR> + PLAYTRACE_KEY_FD=<fd> (the key's value is read from that fd, exported for play, never echoed or logged;
#      an already-exported key still works for direct use).
set -u
[ $# -ge 2 ] || { echo "usage: run-child.sh <max-turns> <prompt> --output-format json" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); TURNS=$1 PROMPT=$2; shift 2
SID=""; while [ $# -gt 0 ]; do case $1 in --resume) SID=${2:-}; [ -n "$SID" ] || { echo "run-child.sh: --resume needs a session id" >&2; exit 2; }; shift;; esac; shift; done
AFTER=(); [ -z "$SID" ] || AFTER=(--resume "$SID"); [ "${RUN_MODE:-}" != writer ] || AFTER=(--ask)
[ -x "${PLAYTRACE_BIN:-}" ] || { echo "run-child.sh: PLAYTRACE_BIN must name the playtrace binary" >&2; exit 2; }
if [ ${#AFTER[@]} -gt 0 ]; then
  [ -n "${PLAYTRACE_RECORD:-}" ] || { echo "run-child.sh: PLAYTRACE_RECORD is not set" >&2; exit 2; }
  mkdir -p "$PLAYTRACE_RECORD" && PLAYTRACE_RECORD=$(cd "$PLAYTRACE_RECORD" && pwd -P) || exit 2; export PLAYTRACE_RECORD; AFTER+=(--record "$PLAYTRACE_RECORD")
  [ "${RUN_MODE:-}" != writer ] || PLAYTRACE_RUN=$(dirname "$(dirname "$PLAYTRACE_RECORD")")   # only for the run's settings: the model is told nothing of the run
else unset PLAYTRACE_RECORD; fi
for v in PLAYTRACE_BIN PLAYTRACE_RUN PLAYTRACE_MODEL PLAYTRACE_PROVIDER PLAYTRACE_MAX_COST_USD; do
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
# play runs from an empty folder under a per-user private parent (mode 700, ours, not a symlink), never directly in shared /tmp.
BASE=$(cd "${TMPDIR:-/tmp}" && pwd -P) || exit 2
ME=$(id -u); PRIV=$BASE/playtrace-$ME
mkdir -m 700 "$PRIV" 2> /dev/null
OWNER=$(stat -c %u "$PRIV" 2> /dev/null || stat -f %u "$PRIV" 2> /dev/null)   # GNU first: GNU `stat -f` prints to stdout before failing
{ [ -d "$PRIV" ] && [ ! -L "$PRIV" ] && [ "$OWNER" = "$ME" ]; } || { echo "run-child.sh: $PRIV is not a real directory owned by uid $ME: refusing" >&2; exit 2; }
chmod 700 "$PRIV" || exit 2
CWD=$(mktemp -d "$PRIV/rig.XXXXXX") || exit 2
RUN=$(cd "$PLAYTRACE_RUN" && pwd -P) || exit 2; export PLAYTRACE_RUN=$RUN; OUT=${PLAYTRACE_RECORD:-$RUN/cycle}; mkdir -p "$OUT"
BEFORE=$(python3 -I "$HERE/result.py" count "$RUN"); RC=1
emit() { python3 -I "$HERE/result.py" result "$RUN" "$PLAYTRACE_PROVIDER" "$RC" "$BEFORE" "$OUT/play.out"; rm -rf "$CWD"; }
trap emit EXIT
ARGS=(play --provider "$PLAYTRACE_PROVIDER" --model "$PLAYTRACE_MODEL" --max-turns "$TURNS" --max-acts "$(python3 -I "$HERE/result.py" budget "$RUN")")
TOKEN_ONLY=0; [ "$PLAYTRACE_PROVIDER" = openai-chat ] && [ -n "${PLAYTRACE_MAX_TOKENS:-}" ] && TOKEN_ONLY=1
[ "$PLAYTRACE_PROVIDER" = nvidia ] || [ "$TOKEN_ONLY" = 1 ] || ARGS+=(--max-cost-usd "$PLAYTRACE_MAX_COST_USD")
[ -z "${PLAYTRACE_MAX_TOKENS:-}" ] || ARGS+=(--max-tokens "$PLAYTRACE_MAX_TOKENS")
[ -z "${PLAYTRACE_BASE_URL:-}" ] || ARGS+=(--base-url "$PLAYTRACE_BASE_URL")
[ -z "$API_KEY_ENV" ] || ARGS+=(--api-key-env "$API_KEY_ENV")
[ "${PLAYTRACE_ALLOW_PAID:-}" != 1 ] || ARGS+=(--allow-paid)
ARGS+=(--prompt "$PROMPT" ${AFTER[@]+"${AFTER[@]}"})   # bash 3.2 calls an empty array unset
cd "$CWD" && "$PLAYTRACE_BIN" "${ARGS[@]}" > "$OUT/play.out" 2>> "$OUT/play.err"
RC=$?
[ ${#AFTER[@]} -eq 0 ] || [ "$RC" = 0 ] || exit 1
exit 0
