#!/bin/sh
# The stub child of test_relay.sh: stands in for players/claude-mcp/run-child.sh (same arguments: <max-turns> <prompt> [flags]) and plays through MCP like the
# real child: stub_mcp.py starts the connector the way the profile's .mcp.json does and speaks JSON-RPC to it. @CTL@, @T@ and @HERE@ are filled in per test directory.
# The control file (shell variables) sets MODEL (unset: "stub-" and the model the harness asked for in PLAYTRACE_MODEL) COST and the behaviours: STEPS=<n> (stop after n step calls), EARLY=<n> (give up after n step calls: the run stays open),
# BADTOOL=<name> (the trace has a call to a tool that is not the game's), NOTRACE=1 (no trace is left), MAXTURNS=1 (report error_max_turns, as the CLI does at --max-turns), PASTBUDGET=1 (one more step after the run closed), PNOTES=<n> (note calls during play),
# NOSID_AT=<n> / NOSID_ALL=1 (no session_id), NOACTS_AT=<n> (the n-th play launch makes no step), BADJSON=1 (prints no JSON), HOLD=<secs> (a play launch that has made its
# marker $T/holding sleeps that long before it plays: a test can signal the relay mid-session), EXITRC=<n> (exit with n after printing its result), POISON_SCRATCH=1 (a play launch
# fills the note method's scratch directory, so the harness refuses the note method: a failure inside the relay's note-method step), WRAPFAIL=<sub>:<n> (the binary wrapper
# fails the n-th call of subcommand <sub> counted from this launch: the wrapper reads $T/wrapfail, this launch resets $T/wrapcount).
# Resumed turns (--resume SID, the reflect role): RCOST (0.02) RMODEL RMAX=1 RNOCOST=1 RNOJSON=1 RNOTES (1). A fresh `ask` call (RUN_MODE=writer) prints one canned result (model RMODEL or the play's, cost RCOST).
# Counters: lcnt (all launches), pcnt (play), rcnt (reflect). Every launch's flags, env and prompt are saved as launch.<n>.*, its tool calls as calls.<n>.log.
TURNS=$1; PROMPT=$2; . "@CTL@"; T="@T@"; HERE="@HERE@"
MODEL=${MODEL-stub-${PLAYTRACE_MODEL:-}}   # a control file with no MODEL line (the plumbing run's) answers with the model the harness asked for
RESUME=""; prev=""; for a in "$@"; do [ "$prev" = --resume ] && RESUME=$a; prev=$a; done
bump() { n=$(( $(cat "$T/$1" 2>/dev/null || echo 0) + 1 )); echo $n > "$T/$1"; }
bump lcnt; l=$(cat "$T/lcnt"); shift 2
echo "$*" | sed 's/ --resume [^ ]*//' > "$T/launch.$l.flags"
env | grep -v '^\(_\|PWD\|OLDPWD\|SHLVL\)=' | sort > "$T/launch.$l.env"
if [ -n "${PLAYTRACE_KEY_FD:-}" ]; then eval "IFS= read -r kv <&$PLAYTRACE_KEY_FD"; echo "$PLAYTRACE_KEY_ENV=$kv" >> "$T/launch.$l.env"; fi   # the key arrives on an fd, as run-child.sh gets it
echo "$0 $TURNS $PROMPT $*" >> "$T/child.argv"
echo "$TURNS" > "$T/launch.$l.turns"; printf '%s' "$PROMPT" > "$T/launch.$l.prompt"
if [ "${RUN_MODE:-}" = writer ]; then   # a fresh `ask` call of a note method (no MCP, no tools): one canned result with the model it was asked for, a cost of its own (not cumulative)
  [ "${RNOCOST:-}" = 1 ] && wcost=null || wcost=${RCOST:-0.02}; bump wcnt
  printf '{"type":"result","subtype":"success","is_error":false,"result":"reflection: a note the stub wrote","session_id":"writer-%s","num_turns":1,"total_cost_usd":%s,"modelUsage":{"%s":{}}}\n' "$(cat "$T/wcnt")" "$wcost" "${RMODEL:-$MODEL}"
  exit 0
fi
for v in PLAYTRACE_BIN PLAYTRACE_RUN PLAYTRACE_GAME PLAYTRACE_ROLE PLAYTRACE_WORKSPACE PLAYTRACE_MODEL; do eval "[ -n \"\${$v:-}\" ]" || echo "launch $l: $v is not set" >> "$T/bad"; done
addcost() { awk -v a="$(cat "$T/cum.$1")" -v b="$2" 'BEGIN{printf "%.6f\n", a+b}'; }
js() { [ -n "$1" ] && printf '%s' "$1" || printf 'null'; }
play() {   # play LIMIT: one MCP session; the script's fields come from the control file
  printf '{"model":"%s","cost":%s,"sid":%s,"steps":%s,"early":%s,"max_turns":%s,"past_budget":%s,"notes":%s,"turn_cap":%s,"result":"%s","log":"%s","reflect_notes":%s,"bad_tool":%s,"no_trace":%s}\n' \
    "$MODEL" "$(js "$TOT")" "$([ -n "$SID" ] && printf '"%s"' "$SID" || printf null)" "$(js "$1")" "$(js "${EARLY:-}")" "$([ "${MAXTURNS:-}" = 1 ] && echo true || echo false)" \
    "$([ "${PASTBUDGET:-}" = 1 ] && echo true || echo false)" "${PNOTES:-0}" "$TURNS" "${RESULT:-played}" "$T/calls.$l.log" "${RNOTES:-1}" \
    "$([ -n "${BADTOOL:-}" ] && printf '"%s"' "$BADTOOL" || printf null)" "$([ "${NOTRACE:-}" = 1 ] && echo true || echo false)" > "$T/script.$l.json"
  python3 -I "$HERE/scripts/stage_c/stub_mcp.py" "$HERE/players/claude-mcp" "$T/script.$l.json" > "$T/out.$l" 2> "$T/err.$l"; rc=$?
  if [ "${BADJSON:-}" = 1 ]; then echo "not json"; else cat "$T/out.$l"; fi
  [ -s "$T/out.$l" ] || { cat "$T/err.$l" >&2; echo "launch $l: the MCP client printed nothing" >> "$T/bad"; }
  return $rc
}
if [ -n "$RESUME" ]; then   # a resumed turn: the reflect role on the closed run
  [ "$PLAYTRACE_ROLE" = reflect ] || echo "resume $l: role is ${PLAYTRACE_ROLE:-none}" >> "$T/bad"
  bump rcnt; [ "$TURNS" = 6 ] || [ "$TURNS" = 1 ] || echo "reflect turns $TURNS" >> "$T/bad"
  [ "${RNOJSON:-}" = 1 ] && exit 1
  M=${RMODEL:-$MODEL}; MODEL=$M; SID=$RESUME; STEPS=""; EARLY=""; PASTBUDGET=""; PNOTES=0; RESULT=reflected
  [ "${RMAX:-}" = 1 ] && MAXTURNS=1 || MAXTURNS=""
  addcost "$RESUME" "${RCOST:-0.02}" > "$T/cum.$RESUME.new"; mv "$T/cum.$RESUME.new" "$T/cum.$RESUME"
  TOT=$(cat "$T/cum.$RESUME"); [ "${RNOCOST:-}" = 1 ] && TOT=""
  play ""; exit $?
fi
bump pcnt; pc=$(cat "$T/pcnt"); SID=sid-$pc
rm -f "$T/wrapcount"; [ -n "${WRAPFAIL:-}" ] && echo "$WRAPFAIL" > "$T/wrapfail"
if [ -n "${POISON_SCRATCH:-}" ]; then d=$(dirname "$PLAYTRACE_BIN")/../scratch/$(tr -d '\n' < "$PLAYTRACE_RUN/run.id"); mkdir -p "$d" && : > "$d/poison"; fi
if [ -n "${HOLD:-}" ]; then : > "$T/holding"; sleep "$HOLD"; fi
{ [ "${NOSID_AT:-}" = "$pc" ] || [ -n "${NOSID_ALL:-}" ]; } && SID=""
echo "$COST" > "$T/cum.sid-$pc"; TOT=$COST
STEPS=${STEPS:-}; [ "${NOACTS_AT:-}" = "$pc" ] && STEPS=0
play "$STEPS"; rc=$?; [ -n "${EXITRC:-}" ] && exit "$EXITRC"; exit $rc
