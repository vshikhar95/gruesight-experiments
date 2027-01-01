#!/usr/bin/env bash
# Run one built-in Rig player (`gruesight play`) and print ONE Claude-shaped result JSON on stdout, whatever happens to play.
# usage: run-child.sh <max-turns> <prompt> --output-format json [--resume <session id>]      (other args after the prompt are ignored)
# --resume continues the session of the run's player (its transcript in GRUESIGHT_RUN); RUN_MODE=writer is a fresh question with no tools and no run. Both are what a note method
# or probe asks for after a run: they record into GRUESIGHT_RECORD (<run>/cycle/note or probe), and exit 1 when the call failed. A player's own launch always exits 0.
# env: GRUESIGHT_BIN, GRUESIGHT_RUN (+ the binding play reads itself: GRUESIGHT_GAME, ROLE, NOTEBOOK, MEMORY_WRITE, ...), GRUESIGHT_MODEL,
#      GRUESIGHT_PROVIDER (openrouter|nvidia|openai-chat|local), GRUESIGHT_BASE_URL (optional), GRUESIGHT_MAX_COST_USD, GRUESIGHT_ALLOW_PAID (1 or empty),
#      GRUESIGHT_API_KEY_ENV (optional uppercase env var name), GRUESIGHT_MAX_TOKENS (optional positive int; for openai-chat lets a reply omit its cost; reported cost is still capped in dollars),
#      GRUESIGHT_KEY_ENV=<UPPERCASE_VAR> + GRUESIGHT_KEY_FD=<fd> (the key's value is read from that fd, exported for play, never echoed or logged;
#      an already-exported key still works for direct use).
set -u
[ $# -ge 2 ] || { echo "usage: run-child.sh <max-turns> <prompt> --output-format json" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); TURNS=$1 PROMPT=$2; shift 2
SID=""; while [ $# -gt 0 ]; do case $1 in --resume) SID=${2:-}; [ -n "$SID" ] || { echo "run-child.sh: --resume needs a session id" >&2; exit 2; }; shift;; esac; shift; done
AFTER=(); [ -z "$SID" ] || AFTER=(--resume "$SID"); [ "${RUN_MODE:-}" != writer ] || AFTER=(--ask)
[ -x "${GRUESIGHT_BIN:-}" ] || { echo "run-child.sh: GRUESIGHT_BIN must name the gruesight binary" >&2; exit 2; }
if [ ${#AFTER[@]} -gt 0 ]; then
  [ -n "${GRUESIGHT_RECORD:-}" ] || { echo "run-child.sh: GRUESIGHT_RECORD is not set" >&2; exit 2; }
  mkdir -p "$GRUESIGHT_RECORD" && GRUESIGHT_RECORD=$(cd "$GRUESIGHT_RECORD" && pwd -P) || exit 2; export GRUESIGHT_RECORD; AFTER+=(--record "$GRUESIGHT_RECORD")
  [ "${RUN_MODE:-}" != writer ] || GRUESIGHT_RUN=$(dirname "$(dirname "$GRUESIGHT_RECORD")")   # only for the run's settings: the model is told nothing of the run
else unset GRUESIGHT_RECORD; fi
for v in GRUESIGHT_BIN GRUESIGHT_RUN GRUESIGHT_MODEL GRUESIGHT_PROVIDER GRUESIGHT_MAX_COST_USD; do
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
# play runs from an empty folder under a per-user private parent (mode 700, ours, not a symlink), never directly in shared /tmp.
BASE=$(cd "${TMPDIR:-/tmp}" && pwd -P) || exit 2
ME=$(id -u); PRIV=$BASE/gruesight-$ME
mkdir -m 700 "$PRIV" 2> /dev/null
OWNER=$(stat -c %u "$PRIV" 2> /dev/null || stat -f %u "$PRIV" 2> /dev/null)   # GNU first: GNU `stat -f` prints to stdout before failing
{ [ -d "$PRIV" ] && [ ! -L "$PRIV" ] && [ "$OWNER" = "$ME" ]; } || { echo "run-child.sh: $PRIV is not a real directory owned by uid $ME: refusing" >&2; exit 2; }
chmod 700 "$PRIV" || exit 2
CWD=$(mktemp -d "$PRIV/rig.XXXXXX") || exit 2
RUN=$(cd "$GRUESIGHT_RUN" && pwd -P) || exit 2; export GRUESIGHT_RUN=$RUN; OUT=${GRUESIGHT_RECORD:-$RUN/cycle}; mkdir -p "$OUT"
BEFORE=$(python3 -I "$HERE/result.py" count "$RUN"); RC=1
emit() { python3 -I "$HERE/result.py" result "$RUN" "$GRUESIGHT_PROVIDER" "$RC" "$BEFORE" "$OUT/play.out"; rm -rf "$CWD"; }
trap emit EXIT
ARGS=(play --provider "$GRUESIGHT_PROVIDER" --model "$GRUESIGHT_MODEL" --max-turns "$TURNS" --max-acts "$(python3 -I "$HERE/result.py" budget "$RUN")")
[ "$GRUESIGHT_PROVIDER" = nvidia ] || ARGS+=(--max-cost-usd "$GRUESIGHT_MAX_COST_USD")
# openai-chat with a token cap: a reply with no cost does not stop play, and the dollar cap still holds for what is reported
[ "$GRUESIGHT_PROVIDER" != openai-chat ] || [ -z "${GRUESIGHT_MAX_TOKENS:-}" ] || ARGS+=(--allow-unknown-cost)
[ -z "${GRUESIGHT_MAX_TOKENS:-}" ] || ARGS+=(--max-tokens "$GRUESIGHT_MAX_TOKENS")
[ -z "${GRUESIGHT_BASE_URL:-}" ] || ARGS+=(--base-url "$GRUESIGHT_BASE_URL")
[ -z "$API_KEY_ENV" ] || ARGS+=(--api-key-env "$API_KEY_ENV")
[ "${GRUESIGHT_ALLOW_PAID:-}" != 1 ] || ARGS+=(--allow-paid)
ARGS+=(--prompt "$PROMPT" ${AFTER[@]+"${AFTER[@]}"})   # bash 3.2 calls an empty array unset
cd "$CWD" && "$GRUESIGHT_BIN" "${ARGS[@]}" > "$OUT/play.out" 2>> "$OUT/play.err"
RC=$?
[ ${#AFTER[@]} -eq 0 ] || [ "$RC" = 0 ] || exit 1
exit 0
