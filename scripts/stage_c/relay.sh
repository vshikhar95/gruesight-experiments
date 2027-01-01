#!/usr/bin/env bash
# The relay: runs an experiment. For every planned run it forks the plan's checkpoint run at its tick (the arm's settings plus the `[store]` table the manifest asks for),
# starts the run's daemon, launches one isolated AI player (the arm's connector from the manifest's `[player]` tables, default Claude through players/claude-mcp), ends the run, runs the arm's note method after it,
# checks it (export, replay, leak check) and writes one ledger row. At the end `experiment.py finish` verifies and seals.
# usage: relay.sh --experiment experiment.toml     (PLAYTRACE_WORKSPACE must name the workspace: the relay has no fallback)
#   experiment.py computes the plan in memory (writer chains first, then the readers interleaved by seed_order). The experiment directory is
#   <workspace>/experiments/<game>/<name> (design D14): bin/ (the pinned binary: sha256 and git commit beside it), notebooks/, scratch/. Each session forks its
#   checkpoint run at the checkpoint tick with --config <arm config + [store]> --notebook <nb> (writers: the chain's notebook, shared by the chain's writers;
#   readers: their own copy of the chain's final notebook, or an empty one). cap_usd*stop_at, the session ceiling and the model come from the manifest; the pinned
#   binary must match binary_pin (exit 5, checked before the start is recorded: a mismatch records nothing). Ledger rows go to the workspace database (relay_lib.py `row`, through experiment.py); an idx in the ledger is skipped on a
#   re-run (resume); an edited manifest is refused (exit 2).
# The run: the harness enforces the step budget (the step that spends it closes the run) and the turn cap (3 x the budget unless the manifest says otherwise); the child
#   gets --max-turns = the turn cap. After the child ends the relay reads its own result JSON: `error_max_turns` closes a run still open with `turn_cap`, any other
#   early stop closes it `closed_by_harness`; a run the budget closed needs nothing. The prompt (`playtrace prompt --run`) names the step count only when the run shows it.
# After the run: `playtrace export` into a scratch projection; replay, leak check (a disguised run) and agent-ingest run on it; the note method (note_method.py) and the
#   row come from there. The ledger's run_id is the store id in <run>/run.id.
# env: PLAYTRACE_WORKSPACE (required) RELAY_SRC_BIN (target/release/playtrace) RELAY_CHILD (script replacing the row's launcher, same arguments; for tests)
#      OPENROUTER_API_KEY or NVIDIA_API_KEY (an arm that plays through that provider: its name in the player's env, its value on an inherited fd, never in an argv, a file or a log)
#      RELAY_NO_OTEL=1 (no collector and no agent-ingest; cost from claude.json)
#      RELAY_PILOT=1 (lets a note method run under the 0.10 reflect ceiling when the manifest's reflect ceiling is absent or still a string such as "3x pilot median")
# exit: 0 done or stopped on the cost cap; 2 setup error; 3 a model other than the manifest's ran; 4 a session over the ceiling or of unknown cost (the note method's too);
#       5 the pinned binary changed; 6 the start gate refused (freeze record, pins, claims, `pre` tests, or a sealed experiment); 7 the ledger check failed.
#       `experiment.py finish` runs at every exit after the manifest is read and the experiment started (G3). A relay that exits 0 gets plain `finish`: verify, seal
#       when complete or stopped at the cap, write status.json; if the experiment is not sealed afterwards the exit becomes 7. Any other status (a crash path: 2-6) gets
#       `finish --no-seal`: verify and status.json, never a seal, and the status is kept. Exits before the experiment is started run nothing.
#       A session whose cost is not on the books when the relay leaves (the child ran, no row) is put into rejected.jsonl by the exit trap, through the layer's own reject path (see
#       the comment at `lost_session`); a relay killed with SIGKILL leaves a run directory that the next start turns into the same line.
#       One relay per experiment: after `start` the relay takes an exclusive flock on <experiment dir>/relay.lock (relay_lib `lock`, a holder process that ends with the relay) and
#       refuses with exit 2 naming the other relay's pid when it is held; only then does it recover a leftover session. Everything it prints on stderr is also appended to
#       <experiment dir>/relay.log. `playtrace run-counts` exits 3 for a run that is still open: only that status makes the relay close the run; any other failure is an error (exit 2).
#       PY (default <repo>/.venv/bin/python, made by `make venv`; it must have pytest) is the interpreter of every Python call.
set -u
HERE=$(cd "$(dirname "$0")/../.." && pwd)
if [ -z "${PY:-}" ]; then if [ -x "$HERE/.venv/bin/python" ]; then PY=$HERE/.venv/bin/python; else echo "relay: no .venv and PY is unset (run 'make venv', or set PY to a Python 3.11+ with pytest)" >&2; exit 2; fi; fi   # the one interpreter for every Python call here (SQLite >= 3.51.3)
"$PY" -I -c 'import sqlite3,sys;sys.exit(0 if sqlite3.sqlite_version_info >= (3, 51, 3) else 1)' 2> /dev/null \
  || { echo "relay: PY=$PY is missing or has SQLite older than 3.51.3 (set PY to a Python 3.11+ with a newer SQLite)" >&2; exit 2; }
"$PY" -m pytest --version > /dev/null 2>&1 \
  || { echo "relay: PY=$PY has no pytest, which the start gate needs (run 'make venv', or set PY to the venv python)" >&2; exit 2; }
lib() { "$PY" -I "$HERE/scripts/stage_c/relay_lib.py" "$@"; }   # $PY is quoted: a path with a space is one word
CUR_RUN="" COL="" PLAN="" EXPMODE="" BIN="" GAME="" DIE_MSG="" LOCKPID="" LOCKSUB="" LOGPID=""
# The states the relay can be in, for the cost of a session. IN_SESSION is the whole state; S_* say which session.
#   1. before a session (IN_SESSION empty): nothing is spent. The trap closes a run it forked (CUR_RUN) and records nothing. A fork, a daemon start or a prompt that failed is here.
#   2. a child launched for a plan index and no row yet (IN_SESSION=1, from just before the child is launched): money may have been spent. Whatever way the relay leaves this state
#      other than 3 (a `die` at close, export, the note method or the probe; SIGINT, SIGTERM or SIGHUP, which the traps below turn into an exit; a crash), the exit trap calls
#      `lost_session`, which writes ONE line to rejected.jsonl through relay_lib `lost` (exp_ledger.reject, the path `insert_row` uses; the shell never appends to the file): the plan
#      index, the run id, the child's cost from its result JSON (left out when unreadable: `total` then fails closed until a person resolves it), and the paid calls of the note method
#      and the probe from the harness's call log. SIGKILL cannot be handled: the next start finds the run directory (cycle/relay.launched) and does the same (`recover_leftovers`).
#   3. the row inserted, or rejected by the layer itself (a line already in rejected.jsonl): IN_SESSION is cleared at once and the trap records nothing more.
IN_SESSION="" S_PIDX="" S_IDX="" S_RUNID="" S_RUN=""
# exit trap, installed before anything can fail: cleanup (a run still open is closed by the harness), then (EXPMODE is set once the experiment is started) G3 `finish`.
cleanup() {
  if [ -n "$CUR_RUN" ]; then
    env -u CLAUDE_CODE_SESSION_ID "$BIN" daemon stop "$CUR_RUN" > /dev/null 2>&1
    env -u CLAUDE_CODE_SESSION_ID "$BIN" close "$CUR_RUN" --reason closed_by_harness --game "$GAME" > /dev/null 2>&1
  fi
  [ -n "$COL" ] && kill "$COL" 2> /dev/null
}
# finish RC: a relay that exited 0 gets `finish` (an unsealed result turns the exit into 7); any other status gets `finish --no-seal` and keeps it (its stderr is kept).
finish() {
  local rc=$1 frc
  if [ "$rc" = 0 ]; then
    "$PY" -I "$HERE/scripts/stage_c/experiment.py" finish "$PLAN"; frc=$?
    [ "$frc" = 0 ] || { echo "relay: finish exited $frc, the experiment is not sealed" >&2; return 7; }
  else
    "$PY" -I "$HERE/scripts/stage_c/experiment.py" finish "$PLAN" --no-seal > /dev/null || echo "relay: finish --no-seal did not complete (exit $?)" >&2
  fi
  return "$rc"
}
# lost_session RC: state 2 above. A failure to write the line is loud and turns a 0 into 4: a session that is on no book must not look like a clean exit.
lost_session() {
  [ -n "$IN_SESSION" ] || return 0
  local out
  if out=$(lib lost "$LEDGER" plan_idx="$S_PIDX" idx="$S_IDX" run_id="$S_RUNID" run="$S_RUN" why="the relay left after launching the child and before its row (exit $1: $DIE_MSG)"); then
    case $out in
      has-row) echo "relay: session $S_IDX ($S_RUNID) already has its ledger row (the signal came after the row was written): nothing to record" >&2;;
      *) echo "relay: session $S_IDX ($S_RUNID) is in rejected.jsonl: it was paid for and has no row" >&2;;
    esac
  else
    echo "relay: COULD NOT record the lost session $S_IDX ($S_RUNID) in rejected.jsonl: its cost is on no book; look in $S_RUN/cycle/claude.json" >&2
    [ "$1" != 0 ] || return 4
  fi
  IN_SESSION=""
  return 0
}
on_exit() {
  local rc=$?
  cleanup
  lost_session "$rc"; local lrc=$?; [ "$rc" != 0 ] || rc=$lrc
  if [ -n "$EXPMODE" ]; then finish "$rc"; rc=$?; fi
  # the experiment's relay lock is released here (the holder also ends by itself when this process is gone). The subshell that runs the holder goes first: it would otherwise print a "Killed: 9" job line for its child.
  [ -n "$LOCKSUB" ] && kill -9 "$LOCKSUB" 2> /dev/null
  [ -n "$LOCKPID" ] && kill -9 "$LOCKPID" 2> /dev/null
  if [ -n "$LOGPID" ]; then exec 2>&-; for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do kill -0 "$LOGPID" 2> /dev/null || break; sleep 0.1; done; fi   # let the log copy drain
  exit "$rc"
}
trap on_exit EXIT
trap 'DIE_MSG="interrupted (SIGINT)"; exit 130' INT; trap 'DIE_MSG="terminated (SIGTERM)"; exit 143' TERM; trap 'DIE_MSG="hung up (SIGHUP)"; exit 129' HUP   # bash runs these when the foreground child has finished
die() { DIE_MSG="$*"; echo "relay: $*" >&2; exit "${2:-2}"; }
usage() { sed -n '2,12p' "$0" >&2; exit 2; }

[ "${1:-}" = --experiment ] && [ $# -eq 2 ] && [ -f "$2" ] || usage
[ -n "${PLAYTRACE_WORKSPACE:-}" ] || die "PLAYTRACE_WORKSPACE is not set: the relay has no fallback workspace"
export PLAYTRACE_WORKSPACE
MAN=$(cd "$(dirname "$2")" && pwd)/$(basename "$2")   # absolute once, so no later cd breaks finish
SENV=$("$PY" -I "$HERE/scripts/stage_c/experiment.py" env "$MAN") || exit 2
eval "$SENV"
# relay.log: everything this relay prints on stderr is also appended to <experiment directory>/relay.log (so a failed overnight session can be reconstructed); the terminal shows what it showed.
# A background `tee` reads a pipe that becomes this shell's stderr; the exit trap closes it and waits for the copy to drain.
mkdir -p "$S_EXP" || exit 2
LOGFIFO=$S_EXP/.relay-log.$$; mkfifo "$LOGFIFO" || exit 2
( trap '' INT TERM HUP; exec tee -a "$S_EXP/relay.log" ) < "$LOGFIFO" >&2 & LOGPID=$!   # it ignores the signals a process group gets: the relay's exit trap still has things to say
exec 2> "$LOGFIFO"; rm -f "$LOGFIFO"
# the workspace databases (`playtrace.db` via core, `experiments.db` via Python), then G2 before anything is spent: the freeze record, pins and `pre` tests must match
# what runs. The binary the gate checks is the pinned copy once there is one, else the one this relay is about to pin. Any refusal is exit 6.
DEFAULT_SRC_BIN=${RELAY_SRC_BIN:-${PLAYTRACE_BIN:-$(command -v playtrace 2>/dev/null || echo "$HERE/../playtrace/target/release/playtrace")}}
if [ -f "$S_EXP/bin/playtrace" ]; then GATE_BIN=$S_EXP/bin/playtrace; else GATE_BIN=$DEFAULT_SRC_BIN; fi
[ -x "$GATE_BIN" ] || die "no binary at $GATE_BIN (set PLAYTRACE_BIN or RELAY_SRC_BIN)"
# the pin is checked on the binary that would be pinned, before the gate and `start` record anything and before it is copied: a mismatch (exit 5) uses up no experiment name and leaves no stale copy in bin/
case $(lib sha "$GATE_BIN") in "$S_PIN"*) ;; *) die "the binary $GATE_BIN is not the manifest's binary_pin $S_PIN" 5;; esac
"$GATE_BIN" workspace init > /dev/null || die "playtrace workspace init failed for $PLAYTRACE_WORKSPACE"
"$PY" -I "$HERE/scripts/stage_c/experiment.py" init || die "experiment.py init failed for $PLAYTRACE_WORKSPACE"
PLAYTRACE_BIN=$GATE_BIN "$PY" -I "$HERE/scripts/stage_c/experiment.py" gate "$MAN" || { echo "relay: the start gate refused (exit 6)" >&2; exit 6; }
"$PY" -I "$HERE/scripts/stage_c/experiment.py" start "$MAN" || exit 2
# one relay per experiment: an exclusive lock on <experiment directory>/relay.lock for the relay's whole life, held by a small Python process (relay_lib `lock`: flock, which the kernel
# drops when the holder dies, so a stale lock cannot exist) that ends when this shell does. A second relay is refused here, before it recovers anything or runs `finish`.
exec 8< <(lib lock "$S_EXP/relay.lock" $$); LOCKSUB=$!
read -r -t 30 -u 8 LOCKLINE || die "could not take the relay lock $S_EXP/relay.lock (no answer from its holder)" 2
case $LOCKLINE in locked\ *) LOCKPID=${LOCKLINE#locked };; *) die "${LOCKLINE#refused: }" 2;; esac
EXPMODE=1 PLAN=$MAN
EXP=$S_EXP GAME=$S_GAME SEED=$S_SEED CAP=$S_CAP
CEIL=$S_CEIL RCEIL=$S_RCEIL   # the manifest's guards; "" = unresolved
[ -n "$S_MODEL" ] || die "the manifest's guards.model is empty: the player's model is pinned from it (--model), so nothing is launched without one" 2
[ -z "$RCEIL" ] && [ -n "${RELAY_PILOT:-}" ] && RCEIL=0.10
LEDGER=$PLAN
# the launcher pin: a sorted walk of players/claude-mcp (path and bytes), or, when an arm uses another connector, one sha over every pinned player folder; it goes into every ledger row
LAUNCHER_SHA=$(lib launchersha "$PLAN") || exit 2
mkdir -p "$EXP/bin" "$EXP/notebooks" "$EXP/scratch" || exit 2; EXP=$(cd "$EXP" && pwd); GAME=$(cd "$GAME" && pwd) || exit 2
BIN=$EXP/bin/playtrace

# --- pinned binary: copied once, checked before every session
if [ ! -f "$BIN" ]; then
  SRC=$DEFAULT_SRC_BIN; [ -x "$SRC" ] || die "no binary at $SRC (set PLAYTRACE_BIN or RELAY_SRC_BIN)"
  cp "$SRC" "$BIN" && lib sha "$BIN" > "$EXP/bin/sha256" && git -C "$HERE" rev-parse HEAD > "$EXP/bin/commit" || die "cannot pin the binary"
fi
PIN_SHA=$(cat "$EXP/bin/sha256"); PIN_COMMIT=$(cat "$EXP/bin/commit")
case $PIN_SHA in "$S_PIN"*) ;; *) die "pinned binary $PIN_SHA is not the manifest's binary_pin $S_PIN" 5;; esac
check_pin() { [ "$(lib sha "$BIN")" = "$PIN_SHA" ] || die "pinned binary changed ($BIN)" 5; }
# recover_leftovers: a relay killed with SIGKILL (or a machine that went down) cannot run its exit trap. Its session is still on disk: a run directory of this experiment with
# cycle/relay.session. Before anything runs, each one is dealt with: its daemon stopped, its run closed `closed_by_harness`, and, when the child had been launched, the session put
# into rejected.jsonl with whatever cost can be read (`lib lost`, as the trap does). A session that never launched its child spent nothing: its run directory is removed. If any of
# that fails the relay stops and names the commands a person can run (the same ones, by hand).
recover_leftovers() {
  local ckrun d st kind pidx idx rid fix
  while IFS= read -r ckrun; do
    for d in "$(dirname "$ckrun")/$(basename "$ckrun")-$S_NAME-"*; do
      [ -d "$d" ] || continue
      st=$(lib leftover "$LEDGER" "$d") || die "cannot tell what the run directory $d is" 2
      case $st in skip|recorded) continue;; esac
      read -r kind pidx idx rid <<< "$st"
      fix="to do it by hand: playtrace daemon stop $d; playtrace close $d --reason closed_by_harness --game $GAME; playtrace workspace check --close-orphans; then run the relay again"
      env -u CLAUDE_CODE_SESSION_ID "$BIN" daemon stop "$d" > /dev/null 2>&1
      if run_is_open "$d"; then
        env -u CLAUDE_CODE_SESSION_ID "$BIN" close "$d" --reason closed_by_harness --game "$GAME" > /dev/null 2>&1 || die "a session of this experiment was cut short and its run $d could not be closed ($fix)" 2
      fi
      if [ "$kind" = lost ]; then
        lib lost "$LEDGER" plan_idx="$pidx" idx="$idx" run_id="$rid" run="$d" why="found on start: the relay that launched the child was killed before its row" \
          || die "a session of this experiment was cut short after its child was launched and it could not be recorded in rejected.jsonl ($fix)" 2
        echo "relay: found the cut-short session $idx ($rid): closed by the harness, recorded in rejected.jsonl" >&2
      else
        rm -rf "$d"; echo "relay: removed $d: a session cut short before its child was launched (nothing was spent)" >&2
      fi
    done
  done < <(cut -f6 "$CHAINS_TSV" | sort -u)
}
nowdiff() { "$PY" -I -c 'import sys;print(round(float(sys.argv[1])-float(sys.argv[2]),2))' "$(lib now)" "$1"; }

OTEL_ENV=(CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_LOGS_EXPORTER=otlp OTEL_METRICS_EXPORTER=none OTEL_EXPORTER_OTLP_PROTOCOL=http/json
  OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 OTEL_LOGS_EXPORT_INTERVAL=1000 OTEL_LOG_TOOL_DETAILS=1 OTEL_LOG_ASSISTANT_RESPONSES=1)   # what the model says is recorded, its hidden reasoning never is
# collector DIR: start the collector for one phase of a session; it writes DIR/agent-otel.jsonl. stop_collector ends it (it flushes first).
collector() {
  mkdir -p "$1" || die "cannot make $1"
  (cd "$1" && exec "$HERE/tools/otelcol/otelcol" --config "$HERE/otel/collector.yaml" > collector.log 2>&1) & COL=$!
  "$PY" -I -c 'import socket,time
for _ in range(50):
    try: socket.create_connection(("127.0.0.1",4318),0.2).close(); break
    except OSError: time.sleep(0.2)'
}
stop_collector() { [ -z "$COL" ] || { kill -TERM "$COL"; wait "$COL" 2> /dev/null; COL=""; }; }

# run_is_open RUN: 0 when the run is still open in the store (`run-counts` exits 3), 1 when it is closed (exit 0). Any other failure of `run-counts` is an error of its own: it must
# not read as "open", or the relay would try to close a run it cannot even read.
run_is_open() {
  local err rc; err=$("$BIN" run-counts "$1" --json 2>&1 > /dev/null); rc=$?
  case $rc in 0) return 1;; 3) return 0;; *) die "cannot read the counts of the run $1 (run-counts exited $rc: $err)" 2;; esac
}

# unreadable_abort RUN: exit 3 (no model readable) or 4 (no cost) when the child's result JSON gives no cost: no row can be written for the session, whatever follows. The one decision of the
# row path and the note-method path (the exit trap puts the session in rejected.jsonl when the layer has not already).
unreadable_abort() {
  [ "$(lib cost "$1/cycle/claude.json")" = null ] || return 0
  if [ -z "$(lib models "$1/cycle/claude.json")" ]; then die "ABORT: unknown_model (claude.json missing or unreadable, or no model answered) in $1: no row, the session is in rejected.jsonl$(lib errorof "$1/cycle/claude.json")" 3; fi
  die "ABORT: session cost unknown in $1: no row, the session is in rejected.jsonl" 4
}

# after KIND RUN NB: the arm's note method or probe on the closed run (relay_lib `after`), its model calls recorded by the collector of that phase; after_trace KIND RUN ends that
# collector and keeps its file as <run>/cycle/KIND-otel.jsonl. $arm and $SCR are the session's.
after() (
  [ -n "${RELAY_NO_OTEL:-}" ] || export "${OTEL_ENV[@]}"
  lib after "$LEDGER" "$arm" "$1" "$2" "$3" "$2/cycle/claude.json"
)
after_trace() { [ -n "${RELAY_NO_OTEL:-}" ] || { stop_collector; cp "$SCR/$1/agent-otel.jsonl" "$2/cycle/$1-otel.jsonl" 2> /dev/null; }; }

# session IDX ARM ROLE CHAIN SEQ CKRUN CKTICK CFG CSHA NB NBSRC TRY [REPLACES]: one plan row = one run
session() {
  local idx=$1 arm=$2 role=$3 ckrun=$6 cktick=$7 cfg=$8 nb=${10} nbsrc=${11} try=${12} repl=${13:-}
  local pidx=${PLAN_IDX:-$idx} name; name=$S_NAME-$arm-$(printf '%03d' "$idx")
  local out; out=$(dirname "$ckrun")/$(basename "$ckrun")-$name
  [ ! -e "$out" ] || die "$out exists: a session of idx $idx was cut short before its row. If it was launched, its spend is in rejected.jsonl and the experiment cannot seal until a person resolves that line (a replacement row, or deciding it is not a run); then move or remove that run directory"
  local SCR; SCR=$(mktemp -d "$EXP/scratch/$name.XXXXXX")
  check_pin
  local wall_start; wall_start=$(date -u +%Y-%m-%dT%H:%M:%SZ)

  # the notebook: a chain's writers share one file; a reader works on its own copy of the chain's final notebook (or an empty one)
  mkdir -p "$(dirname "$nb")"
  if [ "$nbsrc" != - ]; then cp "$nbsrc" "$nb"; elif [ ! -f "$nb" ]; then : > "$nb"; fi
  cp "$nb" "$SCR/nb.pre.jsonl"
  local note_method="" probe=""   # the arm's note method and probe: the manifest is the one source (a failed lookup is fatal: it must not read as "no method")
  local mout; mout=$(lib methods "$LEDGER" "$arm") || die "cannot read the note method and probe of arm $arm from the manifest"
  read -r note_method probe <<< "$mout"; [ "$note_method" = - ] && note_method=""; [ "$probe" = - ] && probe=""

  # the run's settings: the arm config plus the manifest row's [store] table; the harness enforces the step budget and the turn cap
  local sb tcap
  local rcout; rcout=$(lib runconfig "$LEDGER" "$pidx" "$cfg" "$SCR/run.toml") || die "cannot write the run config of plan row $pidx"
  read -r sb tcap <<< "$rcout"
  local RCSHA; RCSHA=$(lib sha "$SCR/run.toml")   # the exact config file the binary is handed
  # who plays this arm: the one resolver (experiment.player_of) says the connector, model, provider and launcher
  local pout; pout=$(lib player "$LEDGER" "$arm") || die "cannot resolve the player of arm $arm"
  local P_CONNECTOR P_MODEL P_PROVIDER P_BASEURL P_MAXTOKENS P_ALLOWPAID P_WALL P_PTRANSPORT P_LAUNCHER P_KEYENV
  eval "$pout"
  local PLAYER_MODEL=$P_MODEL LAUNCH=${RELAY_CHILD:-$P_LAUNCHER}
  # the older Bash player (players/claude) can run any `playtrace` subcommand: it is a command prefix, not an isolated player, so no experiment runs it
  case $(cd "$(dirname "$LAUNCH")" 2> /dev/null && pwd -P) in "$(cd "$HERE" && pwd -P)/players/claude") die "the launcher $LAUNCH is the Bash player (players/claude), which is not isolated: experiments play through players/claude-mcp, players/codex, players/langchain or players/rig" 2;; esac
  local t0; t0=$(lib now)
  local RUN
  RUN=$(env -u CLAUDE_CODE_SESSION_ID "$BIN" fork "$ckrun" --at "$cktick" --game "$GAME" --out "$out" --config "$SCR/run.toml" --notebook "$nb" 2> "$SCR/fork.err" | sed -n 's/^run //p')
  [ -d "$RUN" ] || die "fork of $ckrun at $cktick failed: $(cat "$SCR/fork.err")"
  local fork_secs; fork_secs=$(nowdiff "$t0")
  CUR_RUN=$RUN
  local RUNID; RUNID=$(tr -d '\n' < "$RUN/run.id")
  mkdir -p "$RUN/cycle"
  # the session's marker: which experiment's relay made this run directory (the next start reads it, `recover_leftovers`): the experiment directory, the plan index, the ledger idx
  printf '%s\n%s\n%s\n' "$EXP" "$pidx" "$idx" > "$RUN/cycle/relay.session"

  # a note method belongs to the arm's WRITER runs: a reader never runs it and its settings must write no notes after the run (readers never write). A writer whose run settings ask for a memory
  # write mode that disagrees with its manifest is refused before anything is spent.
  local WRITE READ WINDOW; WRITE=$(lib setting "$RUN" write); READ=$(lib setting "$RUN" read); WINDOW=$(lib setting "$RUN" window)
  local refuse=""
  if [ "$role" = reader ]; then
    note_method=""
    case $WRITE in reflect-self|reflect-writer) refuse="a reader's run settings write notes by $WRITE, but readers never write notes (a note method belongs to the arm's writers)";; esac
  else
    case $WRITE in
      reflect-self|reflect-writer) [ -n "$note_method" ] || refuse="its run settings write notes by $WRITE, but the manifest names no note_method for the arm";;
      *) [ -z "$note_method" ] || refuse="the manifest names note_method $note_method for the arm, but its run settings (memory.write = ${WRITE:-off}) write no notes after the run";;
    esac
  fi
  [ -z "$refuse" ] && [ -n "$note_method" ] && [ -z "$RCEIL" ] && refuse="reflect ceiling unresolved (guards.reflect_ceiling_usd = \"${S_RCEIL_RAW:-}\"): resolve it to a number, or set RELAY_PILOT=1 for a pilot (0.10)"
  if [ -n "$refuse" ]; then
    env -u CLAUDE_CODE_SESSION_ID "$BIN" close "$RUN" --reason closed_by_harness --game "$GAME" > /dev/null 2>&1; CUR_RUN=""; rm -rf "$RUN"
    die "arm $arm: $refuse" 2
  fi

  # the child's prompt: the template's user part, which names the step count only when the run shows it
  "$BIN" prompt --transport "$P_PTRANSPORT" --acts "$sb" --run "$RUN" --part user > "$RUN/cycle/prompt.txt" || die "cannot build the prompt for $RUN"
  local P; P=$(cat "$RUN/cycle/prompt.txt")
  # the hash is of the string the child is sent (P, without the file's trailing newlines), and an empty hash refuses before anything is spent
  local PSHA; PSHA=$(printf %s "$P" | lib sha /dev/stdin); [ -n "$PSHA" ] || die "cannot hash the prompt sent to the child ($RUN)" 2

  # the daemon owns the run's engine; the connector talks to it
  t0=$(lib now)
  env -u CLAUDE_CODE_SESSION_ID "$BIN" daemon start "$RUN" --game "$GAME" --idle-secs 3600 > "$RUN/cycle/daemon-start.log" 2>&1 || die "daemon start failed for $RUN: $(cat "$RUN/cycle/daemon-start.log")"
  local daemon_start_secs; daemon_start_secs=$(nowdiff "$t0")

  if [ -z "${RELAY_NO_OTEL:-}" ]; then
    collector "$SCR"
  fi
  # From here to the row the relay is "in a session" (state 2 in the comment at the top): the marker is written first so a SIGKILL leaves a directory the next start can price.
  S_PIDX=$pidx S_IDX=$idx S_RUNID=$RUNID S_RUN=$RUN
  : > "$RUN/cycle/relay.launched"
  IN_SESSION=1
  # the play turn: an env -i child (isolated profile) through the launcher; the connector gets everything it needs as explicit variables
  local ev=() cenv=()
  local SJ=$RUN/cycle/claude.json   # the child's result JSON is written straight into the run's cycle directory: a relay that dies later can still read what the session cost
  [ -z "${RELAY_NO_OTEL:-}" ] && ev=("${OTEL_ENV[@]}")
  { [ "$READ" = on ] || [ "$WRITE" = free ]; } && cenv+=(PLAYTRACE_NOTEBOOK="$nb")
  cenv+=(PLAYTRACE_MEMORY_WRITE="$([ "$WRITE" = free ] && echo free || echo off)")
  [ "$WINDOW" = fork ] && cenv+=(PLAYTRACE_EXPERIENCE_SINCE_FORK=1)
  # the player's key (when the provider uses one): its NAME goes in the env, its VALUE on fd 7 from a builtin, so it is never in an argv, a file or a log
  local kv=""; [ -z "$P_KEYENV" ] || { cenv+=(PLAYTRACE_KEY_ENV="$P_KEYENV" PLAYTRACE_KEY_FD=7); kv=${!P_KEYENV:-}; }
  env -i HOME="$HOME" PATH="$PATH" USER="${USER:-}" LOGNAME="${LOGNAME:-${USER:-}}" TERM="${TERM:-xterm}" ${TMPDIR:+"TMPDIR=$TMPDIR"} PLAYTRACE_ADAPTER_STDERR="$SCR/adapter-stderr.log" PLAYTRACE_MODEL="$PLAYER_MODEL" \
    PLAYTRACE_PROVIDER="$P_PROVIDER" PLAYTRACE_BASE_URL="$P_BASEURL" PLAYTRACE_API_KEY_ENV="$P_KEYENV" PLAYTRACE_MAX_COST_USD="$CEIL" PLAYTRACE_MAX_TOKENS="$P_MAXTOKENS" PLAYTRACE_ALLOW_PAID="$P_ALLOWPAID" PLAYTRACE_WALL_SECS="$P_WALL" \
    PLAYTRACE_WORKSPACE="$PLAYTRACE_WORKSPACE" PLAYTRACE_BIN="$BIN" PLAYTRACE_ROLE=player PLAYTRACE_RUN="$RUN" PLAYTRACE_GAME="$GAME" \
    ${cenv[@]+"${cenv[@]}"} ${ev[@]+"${ev[@]}"} "$LAUNCH" "$tcap" "$P" --output-format json \
    7< <(printf '%s' "$kv") < /dev/null > "$SJ" 2> "$RUN/cycle/claude.err"
  stop_collector
  cp "$SCR/agent-otel.jsonl" "$RUN/cycle/" 2> /dev/null

  # end the run. The child's own result says why it stopped (the turn count is never assumed): error_max_turns is the turn cap, any other early stop is the harness's close;
  # a run the budget closed is already closed. Then the daemon is stopped (it has already exited when the run closed).
  env -u CLAUDE_CODE_SESSION_ID "$BIN" daemon status "$RUN" > "$RUN/cycle/daemon-status.log" 2>&1
  if run_is_open "$RUN"; then
    local why=closed_by_harness; [ "$(lib jget "$SJ" subtype)" = error_max_turns ] && why=turn_cap
    env -u CLAUDE_CODE_SESSION_ID "$BIN" close "$RUN" --reason "$why" --game "$GAME" > "$RUN/cycle/close.log" 2>&1 || die "cannot close $RUN as $why: $(cat "$RUN/cycle/close.log")"
  fi
  env -u CLAUDE_CODE_SESSION_ID "$BIN" daemon stop "$RUN" > /dev/null 2>&1
  CUR_RUN=""

  # after the run: the scratch projection (export) with the run's cycle files and private files beside it; replay, the leak check and the ingest run on it
  local PROJ=$SCR/projection
  "$BIN" export "$RUN" "$PROJ" > "$RUN/cycle/export.log" 2>&1 || die "export of $RUN failed: $(cat "$RUN/cycle/export.log")"
  cp -R "$RUN/cycle" "$PROJ/cycle"; [ -d "$RUN/private" ] && cp -R "$RUN/private" "$PROJ/private"

  # the arm's note method, then its probe. note_method.py makes every model call, writes and counts the notes and reads cost and models; the ledger fields come back as JSON.
  local nx=() px=() nfields pfields
  [ -z "$note_method$probe" ] || unreadable_abort "$RUN"   # a session with no readable result cannot be resumed, and its row cannot be written: abort as the row path does (3 or 4)
  if [ -n "$note_method" ]; then
    [ -n "${RELAY_NO_OTEL:-}" ] || collector "$SCR/note"
    nfields=$(after note "$RUN" "$nb") || die "the note method $note_method could not run for $RUN"
    nx=(note_fields="$nfields")
    after_trace note "$RUN"
  fi
  if [ -n "$probe" ]; then
    [ -n "${RELAY_NO_OTEL:-}" ] || collector "$SCR/probe"
    pfields=$(after probe "$RUN" "$nb") || die "the probe $probe could not run for $RUN"
    px=(probe_fields="$pfields")
    after_trace probe "$RUN"
  fi

  # the leak check: a disguised run only. view.log has the core's output; the harness-written files the player saw (prompt, surface.json) are added.
  local lx=() lex; lex=$(lib setting "$RUN" lexicon)
  if [ -n "$lex" ]; then
    local lj hits=-1   # -1 = the check did not run: counted as a leak (fail closed)
    local also=("$RUN/cycle/prompt.txt"); [ -f "$RUN/cycle/surface.json" ] && also+=("$RUN/cycle/surface.json")
    lj=$("$BIN" leak-check "$PROJ" --game "$GAME" --json --also "${also[@]}" 2> "$RUN/cycle/leak.err"); echo "$lj" > "$RUN/cycle/leak.json"
    hits=$("$PY" -I -c 'import json,sys;print(int(json.loads(sys.argv[1])["hits"]))' "$lj" 2> /dev/null || echo -1)
    lx=(leak_hits="$hits")
    [ "$hits" = 0 ] || echo "relay: LEAK in $RUN (hits $hits): the row is INVALID_leak" >&2
  fi

  local irc=0 rrc sid; sid=$(lib sessionof "$RUN/cycle/claude.json")   # by name: the projection has no wall.jsonl to find it in
  if [ -z "${RELAY_NO_OTEL:-}" ] && [ -s "$SCR/agent-otel.jsonl" ]; then "$BIN" agent-ingest "$PROJ" --otel "$SCR/agent-otel.jsonl" ${sid:+--session "$sid"} > "$RUN/cycle/ingest.log" 2>&1; irc=$?; fi
  # what the models said and did goes into the database before the row, which pins it (turns_sha256); then the check that the player used nothing but the game's tools, on the raw trace
  "$BIN" turns ingest "$RUN" --model-requested "$PLAYER_MODEL" >> "$RUN/cycle/ingest.log" 2>&1 || irc=$?
  local trc; lib tracecheck "$LEDGER" "$arm" "$RUN"; trc=$?
  [ -f "$RUN/cycle/trace-check.json" ] || die "cannot check the trace of $RUN"   # the check itself failed: that says nothing about the player, so it is no INVALID_trace row
  t0=$(lib now)
  "$BIN" replay "$PROJ" --game "$GAME" > "$RUN/cycle/replay.log" 2>&1; rrc=$?
  local replay_secs; replay_secs=$(nowdiff "$t0")
  cp "$nb" "$EXP/notebooks/$name.post.jsonl"; cp "$SCR/nb.pre.jsonl" "$EXP/notebooks/$name.pre.jsonl"

  local line extra=() rx=() rej0; rej0=$(lib rejcount "$LEDGER" 2> /dev/null || echo -1)
  [ "$role" = writer ] && extra+=(chain_try="$try")
  [ -z "$repl" ] || extra+=(replaces="$repl")
  [ -f "$RUN/cycle/surface.json" ] && rx+=(surface_sha256="$(lib sha "$RUN/cycle/surface.json")")
  rx+=(prompt_sha256="$PSHA")   # the exact text the player was sent (the surface's prompt fields are null: the launcher passes the prompt itself)
  line=$(lib row "$LEDGER" plan_idx="$pidx" idx="$idx" run_id="$RUNID" arm="$arm" run="$PROJ" binary_sha256="$PIN_SHA" \
    wall_start="$wall_start" wall_end="$(date -u +%Y-%m-%dT%H:%M:%SZ)" ingest_rc=$irc replay_rc=$rrc trace_rc=$trc player="$PLAYER_MODEL" launcher_sha256="$LAUNCHER_SHA" run_config_sha256="$RCSHA" \
    nb_name="$(basename "$nb")" nb_pre="$EXP/notebooks/$name.pre.jsonl" ${rx[@]+"${rx[@]}"} ${nx[@]+"${nx[@]}"} ${px[@]+"${px[@]}"} ${lx[@]+"${lx[@]}"} ${extra[@]+"${extra[@]}"}) \
    || {   # a row needs a numeric cost, so a run whose cost or model the child's JSON does not give cannot be recorded: abort. The layer wrote a rejected line when it refused the row; if it
      # did not (it failed before it could), IN_SESSION is still set and the exit trap writes the line.
      [ "$(lib rejcount "$LEDGER" 2> /dev/null || echo -2)" -gt "$rej0" ] && IN_SESSION=""
      unreadable_abort "$RUN"
      die "cannot write the ledger row for $RUN"
    }
  IN_SESSION=""   # state 3: the row is in the ledger
  LAST_STATUS=$("$PY" -I -c 'import json,sys;print(json.loads(sys.argv[1])["status"])' "$line")
  echo "done $arm $idx: $LAST_STATUS"
  LAST_COST=$("$PY" -I -c 'import json,sys;print(json.loads(sys.argv[1])["cost"])' "$line")

  # guards
  [ -f "$RUN/cycle/claude.json" ] && { lib modelcheck "$RUN/cycle/claude.json" "$PLAYER_MODEL" "$P_CONNECTOR" || die "ABORT: a model other than $PLAYER_MODEL ran in $RUN (claude.json)" 3; }
  [ "$LAST_STATUS" = unknown_model ] && die "ABORT: unknown_model (claude.json missing or unreadable, or no model answered) in $RUN$(lib errorof "$RUN/cycle/claude.json")" 3
  [ "$LAST_STATUS" = INVALID_model ] && die "ABORT: INVALID_model in $RUN" 3
  "$PY" -I -c 'import sys
c=sys.argv[1]; sys.exit(1 if c=="None" or float(c)>float(sys.argv[2]) else 0)' "$LAST_COST" "$CEIL" || die "ABORT: session cost $LAST_COST (ceiling $CEIL, or unknown) in $RUN" 4
  # the note method's and the probe's own checks (cost over its ceiling or unknown, a model other than the declared one) are note_method.py's: they fail the method closed in the row.
  # A reflection that stopped at its turn limit (`turn_cap`) is recorded on the row and does not abort the relay.
  local nf; nf=$("$PY" -I -c 'import json,sys;d=json.loads(sys.argv[1]);print(d.get("note_failure") or "none", d.get("probe_cost", 0) is None)' "$line")
  case $nf in cost_over_ceiling*|cost_unknown*|launcher_failed*) die "ABORT: the note method's cost ($nf) in $RUN" 4;; model_mismatch*) die "ABORT: a model other than the declared one ran the note method in $RUN" 3;; *True) die "ABORT: probe cost unknown in $RUN" 4;; esac
  return 0
}

# cost cap, checked before each session; returns 1 to stop
under_cap() {
  local total
  total=$(lib total "$LEDGER") || die "cannot total the ledger; the cap is unchecked" 4
  if "$PY" -I -c 'import sys;sys.exit(0 if float(sys.argv[1])>=float(sys.argv[2]) else 1)' "$total" "$CAP"; then echo "STOP: total $total >= cap $CAP"; return 1; fi
}

# writer_slot TRY <plan row fields...>: the slot's original writer, then (when its note method failed) its one replacement. Resumable: the ledger (slot) says what
# ran. A second failure ends the chain's try: later slots of it are skipped and the notebook stays as it is.
writer_slot() {
  local try=$1 idx=$2 arm=$3 chain=$5 seq=$6 pidx=$2; shift 1
  local o_idx o_ok r_idx r_ok
  [ "$(lib chainended "$LEDGER" "$arm" "$chain" "$try")" = 0 ] || { echo "chain $arm c$chain (try $try) ended: writer $seq skipped"; return 0; }
  read -r o_idx o_ok r_idx r_ok < <(lib slot "$LEDGER" "$arm" "$chain" "$seq" "$try")
  if [ "$o_idx" = - ]; then
    under_cap || exit 0
    local rp=""   # a chain's second try stands in for its first try's writer at this seq (the last row of that slot), and says so with `replaces`
    if [ "$try" != 1 ]; then
      idx=$(lib nextidx "$LEDGER"); local a_idx b_idx; read -r a_idx _ b_idx _ < <(lib slot "$LEDGER" "$arm" "$chain" "$seq" 1)
      rp=$a_idx; [ "$b_idx" = - ] || rp=$b_idx
    fi
    PLAN_IDX=$pidx session "$idx" "${@:2}" "$try" $rp
    read -r o_idx o_ok r_idx r_ok < <(lib slot "$LEDGER" "$arm" "$chain" "$seq" "$try")
  fi
  if [ "$o_ok" = false ] && [ "$r_idx" = - ]; then
    under_cap || exit 0
    echo "writer $arm c$chain w$seq (idx $o_idx): its note method failed, replaced once"
    PLAN_IDX=$pidx session "$(lib nextidx "$LEDGER")" "${@:2}" "$try" "$o_idx"
  fi
}

# a chain that ends with fewer than 2 notes gets one replacement chain: the old notebook is kept as <nb>.try1.jsonl (and in the database as an older generation), the chain's writers run again on a fresh
# notebook (same path, so its readers read the replacement). Below 2 notes again: finish lists it in status.json `short_chains`.
finalize_chains() {
  local idx arm role chain seq ckrun cktick cfg csha nb nbsrc n
  while IFS=$'\t' read -r -u 4 idx arm role chain seq ckrun cktick cfg csha nb nbsrc; do
    [ "$seq" = 1 ] || continue
    n=$(lib nbcount "$nb")
    if [ "$(lib hastry "$LEDGER" "$arm" "$chain" 2)" = 0 ]; then
      [ "$n" -lt 2 ] || continue
      [ -e "${nb%.jsonl}.try1.jsonl" ] || cp "$nb" "${nb%.jsonl}.try1.jsonl"
      "$BIN" notebook restart "$nb" > /dev/null || die "the notebook $nb could not be started again" 2
      echo "chain $arm c$chain ended with $n notes (< 2): one replacement chain"
    fi
    while IFS=$'\t' read -r -u 5 widx warm wrole wchain wseq wckrun wcktick wcfg wcsha wnb wnbsrc; do
      writer_slot 2 "$widx" "$warm" "$wrole" "$wchain" "$wseq" "$wckrun" "$wcktick" "$wcfg" "$wcsha" "$wnb" -
    done 5< <(awk -F'\t' -v a="$arm" -v c="$chain" '$2==a && $4==c' "$CHAINS")
    n=$(lib nbcount "$nb")
    [ "$n" -ge 2 ] || echo "chain $arm c$chain: reflection writes too little to test ($n notes after its replacement chain)"
  done 4< "$CHAINS"
}

CHAINS_TSV=$EXP/scratch/plan.tsv; "$PY" -I "$HERE/scripts/stage_c/experiment.py" tsv "$PLAN" > "$CHAINS_TSV" || die "cannot compute the plan of $PLAN" 2
recover_leftovers
CHAINS=$EXP/scratch/chains.tsv; : > "$CHAINS"; FINALIZED=0
while IFS=$'\t' read -r -u 3 idx arm role chain seq ckrun cktick cfg csha nb nbsrc; do
  [ -d "$ckrun" ] && [ -f "$cfg" ] || die "bad plan line $idx in $PLAN (checkpoint run or config missing)"
  if [ "$role" = writer ]; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$idx" "$arm" "$role" "$chain" "$seq" "$ckrun" "$cktick" "$cfg" "$csha" "$nb" "$nbsrc" >> "$CHAINS"
    mkdir -p "$(dirname "$nb")"; [ "$seq" = 1 ] && [ ! -f "$nb" ] && : > "$nb"
    [ -f "$nb" ] || die "writer $idx: the chain notebook $nb is missing"
    writer_slot 1 "$idx" "$arm" "$role" "$chain" "$seq" "$ckrun" "$cktick" "$cfg" "$csha" "$nb" -
    continue
  fi
  [ "$FINALIZED" = 1 ] || { FINALIZED=1; finalize_chains; }   # the writers are done: replacement chains first, so readers copy the final notebooks
  read -r done_k _ < <(lib state "$LEDGER" "$arm" "$idx"); [ "$done_k" = 0 ] || continue   # resume
  under_cap || exit 0
  if [ "$nbsrc" != - ]; then [ -f "$nbsrc" ] || die "reader $idx: the chain notebook $nbsrc is missing"; fi
  session "$idx" "$arm" "$role" "$chain" "$seq" "$ckrun" "$cktick" "$cfg" "$csha" "$nb" "$nbsrc" 1
done 3< <("$PY" -I "$HERE/scripts/stage_c/experiment.py" tsv "$PLAN")
[ "$FINALIZED" = 1 ] || finalize_chains
exit 0
