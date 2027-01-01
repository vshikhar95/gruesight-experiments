#!/usr/bin/env bash
# Test of relay.sh against the mock adapter with a stub child that plays through MCP (no claude, no network, no OTel collector).
# run: scripts/stage_c/test_relay.sh   (uses target/release/gruesight of this checkout; builds it if missing; PY = a python with pytest, as relay.sh needs)
# Every case runs `relay.sh --experiment` (gate -> start -> fork -> play through MCP -> note method -> ledger row -> finish) on a small manifest, exploratory unless the case is
# about the freeze; case 8 freezes a real manifest after its plumbing run and case 11 plumbing-runs manifests of other plan shapes. The stub child is stub_child.sh (its control file is described in its header), its MCP
# client is stub_mcp.py. ONLY="1 3" runs just those numbered cases. JOBS=4 runs four cases at a time, each in a process and a temporary folder of its own.
set -u
HERE=$(cd "$(dirname "$0")/../.." && pwd)
if [ -z "${PY:-}" ]; then if [ -x "$HERE/.venv/bin/python" ]; then PY=$HERE/.venv/bin/python; else echo "test_relay: no .venv and PY is unset (run 'make venv', or set PY to a Python 3.11+ with pytest)" >&2; exit 2; fi; fi; export PY
RB=${GRUESIGHT_BIN:-${RELAY_SRC_BIN:-$(command -v gruesight 2>/dev/null || echo "$HERE/../gruesight/target/release/gruesight")}}
[ -x "$RB" ] || { echo "test_relay: no gruesight binary at $RB (set GRUESIGHT_BIN or build ../gruesight)" >&2; exit 2; }
unset GRUESIGHT_BIN
if [ "${JOBS:-1}" -gt 1 ] && [ -z "${ONLY:-}" ]; then   # the case numbers are read from this file, so a new case cannot be left out; xargs exits non-zero when any case failed
  L=$(mktemp -d "${TMPDIR:-/tmp}/relay-jobs.XXXXXX"); trap 'rm -rf "$L"' EXIT
  sed -n 's/^if want \([0-9]*\); then$/\1/p' "$0" > "$L/cases"; [ -s "$L/cases" ] || { echo "test_relay: found no cases in $0" >&2; exit 2; }
  L=$L xargs -P "$JOBS" -n 1 sh -c 'JOBS=1 ONLY=$1 "$0" > "$L/$1.log" 2>&1; rc=$?; grep -v "this is not a full run" "$L/$1.log"; [ $rc = 0 ] || { echo "test_relay: case $1 FAILED (exit $rc)"; exit 1; }' "$0" < "$L/cases" || { echo "test_relay: FAILED (above)"; exit 1; }
  echo "test_relay: ok ($(wc -l < "$L/cases" | tr -d ' ') cases, $JOBS at a time)"; exit 0
fi
T=$(cd "$(mktemp -d "${TMPDIR:-/tmp}/relay-test.XXXXXX")" && pwd -P); [ -n "${KEEP:-}" ] || trap 'rm -rf "$T"' EXIT
GAME=$T/game; mkdir -p "$GAME"
printf 'adapter = ["python3", "%s", "--flights"]\nhash_interval = 30\n' "$HERE/tests/mock_adapter.py" > "$GAME/gruesight.toml"
export GRUESIGHT_WORKSPACE=$T/ws; mkdir -p "$GRUESIGHT_WORKSPACE"   # the workspace is NOT the game's runs folder: notebooks, the pinned binary and scratch live in it (design D14)
"$RB" workspace init || { echo "FAIL: workspace init"; exit 1; }
"$PY" -I "$HERE/scripts/stage_c/experiment.py" init || { echo "FAIL: experiment init"; exit 1; }
CTL=$T/ctl; STUB=$T/stub.sh
sed "s#@CTL@#$CTL#; s#@T@#$T#; s#@HERE@#$HERE#" "$HERE/scripts/stage_c/stub_child.sh" > "$STUB"; chmod +x "$STUB"
unset MCP_TOOL_TIMEOUT   # a Claude Code session sets its own, which the launcher would take for the player's
export RELAY_CHILD=$STUB RELAY_NO_OTEL=1 RELAY_SRC_BIN=$RB
relay() { "$HERE/scripts/stage_c/relay.sh" --experiment "$ST/experiment.toml" > "$T/out.log" 2>&1; }
fail() { echo "FAIL: $*"; tail -25 "$T/out.log" 2> /dev/null; exit 1; }
pyc() { "$PY" -I - "$@"; }
resetstub() { rm -f "$T"/wrapfail "$T"/wrapcount "$T"/holding "$T"/lcnt "$T"/pcnt "$T"/rcnt "$T"/bad "$T"/launch.* "$T"/cum.* "$T"/calls.* "$T"/script.* "$T"/out.[0-9]* "$T"/err.[0-9]*; }
EXPDIR() { echo "$GRUESIGHT_WORKSPACE/experiments/${2:-game}/$1"; }
rows() { "$PY" -I "$HERE/scripts/stage_c/relay_lib.py" rows "$ST/experiment.toml"; }   # the ledger's rows, one JSON line each
snap() { rows > "$T/rows.jsonl"; }
NRAN=0 NSKIP=0
want() { if [ -z "${ONLY:-}" ] || case " $ONLY " in *" $1 "*) true;; *) false;; esac; then NRAN=$((NRAN + 1)); return 0; else NSKIP=$((NSKIP + 1)); return 1; fi; }
nrows() { rows | wc -l | tr -d ' '; }
rej() { cat "$(EXPDIR "$1")/rejected.jsonl" 2> /dev/null; }
nrej() { rej "$1" | wc -l | tr -d ' '; }
ctl() { printf 'MODEL=claude-haiku-5-5\nCOST=0.03\n' > "$CTL"; [ $# -eq 0 ] || printf '%s\n' "$@" >> "$CTL"; resetstub; }
# status.json field: sj NAME KEY...
sj() { local n=$1; shift; pyc "$(EXPDIR "$n")/status.json" "$@" <<'EOF'
import json, sys
v = json.load(open(sys.argv[1]))
for k in sys.argv[2:]:
    v = v[k]
print(json.dumps(v) if isinstance(v, (list, dict)) else str(v).lower() if isinstance(v, bool) else v)
EOF
}

# a checkpoint on the mock game: made by the real binary through the workspace, played a little and closed (a checkpoint is a finished run)
mkck() {   # mkck GAMEDIR [lexicon]; CKFLAGS: more flags for `new` (a mode or facts the arms that fork it need)
  local out; out=$(env -u CLAUDE_CODE_SESSION_ID "$RB" new "$1" --start level1 --seed 0 ${2:+--lexicon "$2"} ${CKFLAGS:-} 2> /dev/null | sed -n '1s/^run //p'); [ -d "$out" ] || fail "checkpoint"
  "$RB" act "$out" --game "$1" hold right 20 > /dev/null 2>&1 && "$RB" act "$out" --game "$1" hold right 20 > /dev/null 2>&1 || fail "checkpoint play"
  "$RB" close "$out" --reason closed_by_harness --game "$1" > /dev/null 2>&1 || fail "checkpoint close"
  echo "$out"
}
CK=$(mkck "$GAME"); CKTICK=20
ST=$T/st; mkdir -p "$ST/arms"; printf 'preset = "read"\n' > "$ST/arms/r.toml"; printf 'preset = "learn-free"\n' > "$ST/arms/w.toml"; printf 'preset = "learn"\n' > "$ST/arms/learn.toml"
git -C "$ST" init -q && git -C "$ST" -c core.hooksPath=/dev/null -c user.email=t@t -c user.name=t -c commit.gpgsign=false commit -q --allow-empty -m base || fail "git in the study directory"   # `start` records the manifest's commit
PIN=$(shasum -a 256 "$RB" | cut -c1-16)
NM='note_method = "reflection"'; GUARD5='reflect_ceiling_usd = 0.10'
# the manifest's variable parts: GAMEREL (../game) CKRUN ($CK) EXPL (true) SB (6; empty = none) POSTGUARD (extra [guards] lines) ARM1 ARM2 (extra lines of the arms)
mkhead() {   # mkhead NAME CAP STOP
  printf 'name = "%s"\ngame = "%s"\nbinary_pin = "%s"\ncap_usd = %s\nstop_at = %s\nseed_order = 11\n' "$1" "${GAMEREL:-../game}" "${PINOVERRIDE:-$PIN}" "${2:-5}" "${3:-0.8}"
  [ -z "${SB-6}" ] || printf 'step_budget = %s\n' "${SB-6}"
  printf 'exploratory = %s\n[guards]\nsession_ceiling_usd = 0.20\nmodel = "haiku"\n%s\n[[checkpoint]]\nid = "ck"\nrun = "%s"\ntick = %s\n' "${EXPL:-true}" "${POSTGUARD:-}" "${CKRUN:-$CK}" "$CKTICK"
}
# mkman NAME [CAP STOP]: none (2 readers) and ref (1 chain of 2 writers, 3 readers; the writers write notes during play with the `learn-free` preset)
mkman() {
  { mkhead "$@"; printf '[[arm]]\nid = "none"\nconfig = "arms/r.toml"\nreaders = 2\n%s\n[[arm]]\nid = "ref"\nconfig = "arms/r.toml"\nreaders = 3\nchains = 1\nwriters_per_chain = 2\nwriter_config = "arms/w.toml"\n%s\n' "${ARM1:-}" "${ARM2:-}"; } > "$ST/experiment.toml"
}
# mkone NAME: one arm, one reader
mkone() { { mkhead "$1"; printf '[[arm]]\nid = "solo"\nconfig = "%s"\nreaders = 1\n%s\n' "${SOLOCFG:-arms/r.toml}" "${ARM1:-}"; } > "$ST/experiment.toml"; }
# mknote NAME: the note-method arms: rd (2 readers, no method) and ref (1 chain of 2 writers with the `learn` preset = reflect-self and the `reflection` method, and 1 reader with the
# `read` preset in the SAME arm: a note method belongs to an arm's writers; RDCFG overrides the reader's config)
mknote() {
  { mkhead "$@"; printf '[[arm]]\nid = "rd"\nconfig = "arms/r.toml"\nreaders = 2\n[[arm]]\nid = "ref"\nconfig = "%s"\nreaders = 1\nchains = 1\nwriters_per_chain = 2\nwriter_config = "arms/learn.toml"\n%s\n' "${RDCFG:-arms/r.toml}" "${ARM2-$NM}"; } > "$ST/experiment.toml"
}
# one NAME CONTROL...: a one-run experiment with the stub's control lines; RC = the relay's exit status, rows in $T/rows.jsonl
one() { local n=$1; shift; ctl "$@"; mkone "$n"; relay; RC=$?; snap; }
RUNS=$(dirname "$CK"); CKB=$(basename "$CK")
rowfield() { pyc "$T/rows.jsonl" "$1" "$2" <<'EOF'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
print(rows[int(sys.argv[2])][sys.argv[3]] if len(sys.argv) > 3 else rows[int(sys.argv[2])])
EOF
}
rf() { local i=$1 k=${2:-}; pyc "$T/rows.jsonl" "$i" "$k" <<'EOF'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
r = rows[int(sys.argv[2])]
print(r[sys.argv[3]] if sys.argv[3] else r)
EOF
}

# 1) the whole path: gate -> start -> fork -> play through MCP -> row -> finish. 2 arms, 7 runs; a run that spends its budget is the NORMAL ok row (relay_records_transport)
if want 1; then
ctl PNOTES=1; mkman st1; relay || fail "study exited $?"
snap; ED=$(EXPDIR st1)
pyc "$T/rows.jsonl" "$HERE" "$ED" "$CK" <<'EOF' || fail "study checks"
import hashlib, json, os, sqlite3, sys
rows_f, here, ed, ck = sys.argv[1:]
rows = [json.loads(l) for l in open(rows_f)]
assert [r["idx"] for r in rows] == list(range(1, 8)), [r["idx"] for r in rows]
assert [(r["role"], r["arm"], r["chain"]) for r in rows[:2]] == [("writer", "ref", 1)] * 2 and all(r["role"] == "reader" for r in rows[2:])
sha = open(ed + "/bin/sha256").read().strip()
assert sha == hashlib.sha256(open(ed + "/bin/gruesight", "rb").read()).hexdigest() and len(open(ed + "/bin/commit").read().strip()) == 40
h = hashlib.sha256()   # the launcher pin, computed again here: a sorted walk of players/claude-mcp, path and bytes
base = here + "/players/claude-mcp"
for p in sorted((os.path.join(d, f) for d, ds, fs in os.walk(base) for f in fs if f != ".DS_Store" and "__pycache__" not in d), key=lambda p: os.path.relpath(p, base)):
    h.update(os.path.relpath(p, base).encode() + b"\0" + open(p, "rb").read() + b"\0")
runs = os.path.dirname(ck)
for r in rows:
    run = "%s/%s-st1-%s-%03d" % (runs, os.path.basename(ck), r["arm"], r["idx"])
    assert open(run + "/run.id").read().strip() == r["run_id"] and len(r["run_id"]) == 32, "the ledger's run_id is the store id, not a directory name"
    assert r["status"] == "ok" and r["end_reason"] == "step_budget" and r["steps"] == 6 and r["transport"] == "mcp", r   # spending the budget is the normal end
    c = sqlite3.connect(os.environ["GRUESIGHT_WORKSPACE"] + "/gruesight.db")
    turns = c.execute("SELECT DISTINCT source, model_requested, model_reported FROM model_turns WHERE run_id = ?", (r["run_id"],)).fetchall()
    links = c.execute("SELECT step_seq, step_link FROM turn_calls WHERE run_id = ? AND tool = 'step' ORDER BY turn_n, idx", (r["run_id"],)).fetchall()
    assert turns == [("claude_otel", "haiku", "claude-haiku-5-5")] and [l for _, l in links] == ["tool_use_id"] * 6 and len({s for s, _ in links}) == 6, (turns, links)
    assert len(r["turns_sha256"]) == 64 and json.load(open(run + "/cycle/trace-check.json"))["ok"] is True
    assert r["model"] == "claude-haiku-5-5", "the row records the model the child's result lists, not the one asked for (haiku)"
    assert r["cost"] == 0.03 and r["binary_sha256"] == sha and r["launcher_sha256"] == h.hexdigest() and r["exploratory"] is True
    assert r["surface_sha256"] == hashlib.sha256(open(run + "/cycle/surface.json", "rb").read()).hexdigest()
    assert r["prompt_sha256"] == hashlib.sha256(open(run + "/cycle/prompt.txt", "rb").read().rstrip(b"\n")).hexdigest(), "the hash of the exact prompt the player was sent"
    assert open(run + "/cycle/prompt.txt").read() == "Play as far as you can.", "the budget is hidden: the prompt names no count"
    assert r["nb_read"]["chain_try"] == 1 and "note_method" not in r and r["step_budget"] == 6 and r["ticks"] > 0
w = [r for r in rows if r["role"] == "writer"]
assert [x["nb_read"]["entries"] for x in w] == [0, 1], "writers share one notebook"
nb = [json.loads(l) for l in open(ed + "/notebooks/ref-c1.jsonl")]
assert len(nb) == 2 and all(n["source"] == "play" for n in nb)
for r in rows[2:]:
    assert r["nb_read"]["entries"] == (2 if r["arm"] == "ref" else 0) and (r.get("nb_src") == "ref-c1.jsonl") == (r["arm"] == "ref")
assert sum(1 for _ in open(ed + "/notebooks/ref-c1.jsonl")) == 2, "readers never touch the chain notebook"
EOF
[ ! -e "$T/bad" ] || fail "stub saw a bad call: $(cat "$T/bad")"
# the child: an empty environment but for the harness's variables; the connector's run, game, role and notebook explicit; --max-turns = the turn cap (3 x 6)
pyc "$T" "$ED" "$GAME" <<'EOF' || fail "child launch checks"
import json, os, sys
T, ed, game = sys.argv[1:]
env = dict(l.split("=", 1) for l in open(T + "/launch.1.env").read().splitlines())
ok = {"HOME", "PATH", "USER", "LOGNAME", "TERM", "PWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING", "TMPDIR"}
assert not [k for k in env if k not in ok and not k.startswith("GRUESIGHT_")], sorted(env)
assert env.get("TMPDIR") == (os.environ.get("TMPDIR") or None), "the caller's TMPDIR, and only when it has one"
assert env["GRUESIGHT_MODEL"] == "haiku", "the player's model is pinned from the manifest's guards.model, set by the relay"
assert env["GRUESIGHT_BIN"] == ed + "/bin/gruesight" and env["GRUESIGHT_ROLE"] == "player" and env["GRUESIGHT_GAME"] == game and env["GRUESIGHT_WORKSPACE"] == os.environ["GRUESIGHT_WORKSPACE"]
assert os.path.basename(env["GRUESIGHT_RUN"]).endswith("-st1-ref-001") and env["GRUESIGHT_NOTEBOOK"] == ed + "/notebooks/ref-c1.jsonl" and env["GRUESIGHT_MEMORY_WRITE"] == "free"
assert open(T + "/launch.1.turns").read().strip() == "18" and open(T + "/launch.1.flags").read() == "--output-format json\n"
log = [json.loads(l) for l in open(T + "/calls.1.log")]
assert [c["tool"] for c in log] == ["look", "save_note"] + ["step"] * 6, [c["tool"] for c in log]
env3 = dict(l.split("=", 1) for l in open(T + "/launch.3.env").read().splitlines())   # a reader (read preset): no note tool, no memory write
assert env3["GRUESIGHT_MEMORY_WRITE"] == "off" and [c["tool"] for c in map(json.loads, open(T + "/calls.3.log"))] == ["look"] + ["step"] * 6
EOF
# test_finish_runs_on_every_exit, normal exit: the study ran to its end (exit 0), so `finish` verified and sealed it, and wrote status.json
[ "$(sj st1 state)" = complete ] && [ "$(sj st1 sealed)" = true ] && [ "$(sj st1 rows)" = 7 ] && [ "$(sj st1 planned)" = 7 ] || fail "finish at the normal exit: $(cat "$ED/status.json")"
# the experiment is sealed now: the start gate refuses a second run (exit 6) and nothing is played
relay; rc=$?; [ "$rc" = 6 ] && [ "$(nrows)" = 7 ] && grep -q 'sealed' "$T/out.log" || fail "a sealed experiment is refused by the gate: rc=$rc"
# relay.log keeps what the relay printed on stderr, and the terminal showed the same lines
grep -q 'start gate refused' "$ED/relay.log" && grep -q 'sealed' "$ED/relay.log" && grep -q 'start gate refused' "$T/out.log" || fail "relay.log lacks the relay's stderr: $(cat "$ED/relay.log" 2> /dev/null)"
echo "test_relay: case 1 ok"
fi

# 2) the ends of a run. One run each, the stub told how to behave. turn cap: the child reports error_max_turns, the relay closes the run turn_cap (relay_closes_turn_cap_runs)
if want 2; then
one tc STEPS=2 MAXTURNS=1
[ "$(rf 0 end_reason)" = turn_cap ] && [ "$(rf 0 steps)" = 2 ] && [ "$(rf 0 status)" = ok ] || fail "turn cap: $(rf 0)"
[ "$("$RB" run-counts "$(rf 0 run_id)" --json | "$PY" -I -c 'import json,sys;print(json.load(sys.stdin)["end_reason"])')" = turn_cap ] || fail "the store says another end"
# test_finish_runs_on_every_exit, not sealed: a run that ended short of its budget blocks the seal, so the relay's exit is 7 and status.json says why
[ "$RC" = 7 ] && [ "$(sj tc sealed)" = false ] && [ "$(sj tc state)" = verify_failed ] || fail "turn cap run: rc=$RC $(cat "$(EXPDIR tc)/status.json")"
# any other early stop: the harness closes the run
one es EARLY=2
[ "$(rf 0 end_reason)" = closed_by_harness ] && [ "$(rf 0 steps)" = 2 ] && [ "$(rf 0 status)" = ok ] && [ "$RC" = 7 ] || fail "early stop: rc=$RC $(rf 0)"
# a child that never steps (zero steps): a valid row, closed by the harness
one za NOACTS_AT=1
[ "$(rf 0 steps)" = 0 ] && [ "$(rf 0 end_reason)" = closed_by_harness ] && [ "$(rf 0 status)" = ok ] || fail "no step: rc=$RC $(rf 0)"
# a child that steps past the budget: the budget closed the run, the extra step is refused, the row is the normal one
one pb PASTBUDGET=1
[ "$RC" = 0 ] && [ "$(rf 0 steps)" = 6 ] && [ "$(rf 0 end_reason)" = step_budget ] || fail "past the budget: rc=$RC $(rf 0)"
pyc "$T/calls.1.log" <<'EOF' || fail "the step past the budget was not refused"
import json, sys
last = [json.loads(l) for l in open(sys.argv[1])][-1]
assert last["tool"] == "step" and last["is_error"] is True and "closed" in last["text"], last
EOF
# the trace check: a call to a tool that is not the game's, and a session that left no trace, are each INVALID_trace; the relay goes on (nothing is replayed or replaced) and the row says so
one bt BADTOOL=Bash
[ "$(rf 0 status)" = INVALID_trace ] && [ "$(rf 0 steps)" = 6 ] && grep -q 'TRACE CHECK: player: Bash' "$T/out.log" || fail "a call outside the game's tools: rc=$RC $(rf 0)"
one nt NOTRACE=1
[ "$(rf 0 status)" = INVALID_trace ] && grep -q 'TRACE CHECK: player: no usable trace' "$T/out.log" || fail "no trace: rc=$RC $(rf 0)"
# the older Bash player is not isolated: refused before anything is forked
ctl; mkone bp0; RELAY_CHILD=$HERE/players/claude/run-child.sh relay; RC=$?
[ "$RC" = 2 ] && [ "$(nrows)" = 0 ] && grep -q 'is not isolated' "$T/out.log" || fail "the Bash player must be refused: rc=$RC"
echo "test_relay: case 2 ok"
fi

# 3) the guards and the exit codes: 3 a wrong model, 4 a session over the ceiling, 5 the pinned binary, 6 the gate, 2 setup. 2-6 keep their status and write status.json without a seal
if want 3; then
one wm MODEL=claude-sonnet-5-5
[ "$RC" = 3 ] && [ "$(nrows)" = 1 ] && [ "$(rf 0 status)" = INVALID_model ] && [ "$(sj wm sealed)" = false ] || fail "model guard: rc=$RC"
one um MODEL= BADJSON=1
[ "$RC" = 3 ] && [ "$(nrows)" = 0 ] && [ "$(sj um rejected)" = 1 ] && grep -q unknown_model "$T/out.log" || fail "unknown_model guard: rc=$RC"   # no cost, no row: the rejected line holds the run
one uc COST= 
[ "$RC" = 4 ] && [ "$(nrows)" = 0 ] && [ "$(sj uc rejected)" = 1 ] || fail "unknown cost guard: rc=$RC"
one ce COST=0.5
[ "$RC" = 4 ] && [ "$(nrows)" = 1 ] && [ "$(sj ce sealed)" = false ] && [ "$(sj ce seal_events)" = "[]" ] || fail "ceiling guard: rc=$RC"
ctl; PINOVERRIDE=deadbeefdeadbeef mkone pin; relay; RC=$?
pinrow() { pyc "$GRUESIGHT_WORKSPACE/experiments.db" "game/pin" <<'EOF'
import sqlite3, sys
print(sqlite3.connect(sys.argv[1]).execute("select count(*) from experiments where id = ?", (sys.argv[2],)).fetchone()[0])
EOF
}
# a pin mismatch records nothing: no experiment row (the name stays free), no copy in bin/, no status.json; with the pin corrected the same name starts and finishes
[ "$RC" = 5 ] && [ "$(pinrow)" = 0 ] && [ ! -e "$(EXPDIR pin)/bin/gruesight" ] && [ ! -e "$(EXPDIR pin)/status.json" ] || fail "binary_pin mismatch: rc=$RC rows=$(pinrow)"
ctl; mkone pin; relay; RC=$?
[ "$RC" = 0 ] && [ "$(pinrow)" = 1 ] && [ "$(sj pin sealed)" = true ] || fail "binary_pin corrected, same name: rc=$RC"
# the gate refuses an unfrozen, non-exploratory manifest (exit 6) before anything is spent: no run, no row, no pinned binary, no status.json
ctl; EXPL=false mkone gt; relay; RC=$?
[ "$RC" = 6 ] && grep -q 'start gate refused' "$T/out.log" && [ ! -e "$(EXPDIR gt)/bin" ] && [ ! -e "$(EXPDIR gt)/status.json" ] && ! ls -d "$RUNS"/*-gt-* > /dev/null 2>&1 || fail "gate: rc=$RC"
# no workspace: exit 2, nothing runs
ctl; mkone nw; env -u GRUESIGHT_WORKSPACE "$HERE/scripts/stage_c/relay.sh" --experiment "$ST/experiment.toml" > "$T/out.log" 2>&1; RC=$?
[ "$RC" = 2 ] && grep -q 'GRUESIGHT_WORKSPACE' "$T/out.log" || fail "no workspace: rc=$RC"
# a manifest with no step budget: the harness enforces the budget, so the relay refuses (exit 2) before a run is forked
ctl; SB= mkone nb; relay; RC=$?
[ "$RC" = 2 ] && grep -q 'no step_budget' "$T/out.log" && ! ls -d "$RUNS"/*-nb-* > /dev/null 2>&1 || fail "no step_budget: rc=$RC"
# an edited manifest is refused (the ledger holds its sha)
ctl MODEL=claude-sonnet-5-5; mkone ed; relay; [ $? = 3 ] || fail "ed did not stop on the model guard"; ctl; printf '# edited\n' >> "$ST/experiment.toml"; relay; RC=$?
[ "$RC" = 2 ] && grep -q 'manifest' "$T/out.log" || fail "edited manifest not refused: rc=$RC"
echo "test_relay: case 3 ok"
fi

# 4) the step budget is shown only when the arm says so; the cap stops the relay
if want 4; then
ctl; ARM1='budget_shown = "start"'$'\n''step_deadline_secs = 55'$'\n''rebuild_secs = 77' ARM2='budget_shown = "every_step"' mkman bs; relay || fail "budget_shown study exited $?"; snap
# the daemon's timing settings reach the run: the manifest's values are in the run's config copy (the relay no longer overrides the rebuild time with --ready-secs), and the other arm has the defaults
BSR=$(ls -d "$RUNS/$CKB"-bs-none-* | head -1); BSF=$(ls -d "$RUNS/$CKB"-bs-ref-* | tail -1)
BST=$("$RB" mcp-timeouts "$BSR" --json); echo "$BST" | grep -q '"step_deadline_secs":55' && echo "$BST" | grep -q '"rebuild_secs":77' || fail "the manifest's step_deadline_secs and rebuild_secs did not reach the run config: $BST"
[ "$("$RB" mcp-timeouts "$BSF" --json | grep -o '"rebuild_secs":[0-9]*')" = '"rebuild_secs":600' ] || fail "an arm without the setting does not have the default rebuild time"
! grep -q -e '--ready-secs' "$HERE/scripts/stage_c/relay.sh" || fail "the relay overrides the run's rebuild time"
pyc "$T/rows.jsonl" "$RUNS" "$CKB" "$T" <<'EOF' || fail "budget_shown checks"
import json, sys
f, runs, ck, T = sys.argv[1:]
rows = [json.loads(l) for l in open(f)]
for i, r in enumerate(rows, 1):
    p = open("%s/%s-bs-%s-%03d/cycle/prompt.txt" % (runs, ck, r["arm"], r["idx"])).read()
    assert p == "Play about 6 steps; the session ends after the last one.", (r["arm"], p)
    log = [json.loads(l) for l in open("%s/calls.%d.log" % (T, i))]
    left = ["Steps left" in c["text"] for c in log if c["tool"] == "step"]
    assert (any(left) and all(left[:-1])) == (r["arm"] == "ref"), (r["arm"], left)   # every_step: each result says how many are left; start: none does
EOF
# stop at cap: cap_usd 0.2 * stop_at 0.5 = 0.1 -> 0.03 per session: 4 sessions (0.12 >= 0.1 stops the fifth)
ctl; mkman capped 0.2 0.5; relay || fail "cap run exited $?"
[ "$(nrows)" = 4 ] && grep -q '^STOP: total' "$T/out.log" || fail "cap did not stop the run"
[ "$(sj capped state)" = stopped_at_cap ] && [ "$(sj capped sealed)" = true ] || fail "finish at the cap exit"
echo "test_relay: case 4 ok"
fi

# 5) note methods: the manifest names the method, the arm's settings must agree; the harness resumes the player's session as the reflect role, which writes through MCP
if want 5; then
ctl RNOTES=1 RCOST=0.02; POSTGUARD=$GUARD5 mknote nm1; relay || fail "note-method study exited $?"; snap; ED=$(EXPDIR nm1)
pyc "$GRUESIGHT_WORKSPACE/gruesight.db" "$ED/notebooks/ref-c1.jsonl" <<'EOF' || fail "the notebook file is not what the database holds"
import sqlite3, sys
rows = [r[0] for r in sqlite3.connect(sys.argv[1]).execute("SELECT entry_json FROM notebook_entries WHERE name = 'experiments/game/nm1/notebooks/ref-c1.jsonl' AND generation = 0 ORDER BY seq")]
assert rows and "".join(r + "\n" for r in rows) == open(sys.argv[2]).read(), rows
EOF
[ ! -e "$T/bad" ] || fail "stub saw a bad call: $(cat "$T/bad")"
[ "$(sj nm1 sealed)" = true ] || fail "the writer-chain-and-plain-readers arm did not play through to a sealed result"
pyc "$T/rows.jsonl" "$ED" "$HERE" "$T" <<'EOF' || fail "note-method checks"
import hashlib, json, sys
f, ed, here, T = sys.argv[1:]
rows = [json.loads(l) for l in open(f)]
assert len(rows) == 5 and sorted(r["role"] for r in rows if r["arm"] == "ref") == ["reader", "writer", "writer"], [(r["idx"], r["arm"], r["role"]) for r in rows]
near = lambda a, b: abs(a - b) < 1e-9
for r in rows:
    if r["arm"] == "rd" or r["role"] == "reader":   # a reader never runs the note method, whatever its arm names
        assert "note_method" not in r and "note_launched" not in r and "notes_written" not in r, r
        continue
    assert r["note_method"] == "reflection" and r["note_launched"] is True and r["note_ok"] is True and r["note_failure"] == "none", r
    assert r["notes_written"] == 1 and len(r["note_ids"]) == 1 and near(r["note_cost"], 0.02) and r["note_model"] == "claude-haiku-5-5" and r["status"] == "ok" and r["cost"] == 0.03
    assert len(r["note_method_sha256"]) == 64 and len(r["note_out_sha256"]) == 64
nb = [json.loads(l) for l in open(ed + "/notebooks/ref-c1.jsonl")]
assert len(nb) == 2 and all(n["source"] == "reflection" for n in nb), nb   # the harness set the source: GRUESIGHT_NOTE_SOURCE = the method id
# the launches: play (1) then its resume (2): the same flags, the reflect role, the method's source, the reflect prompt
rd = lambda n, e: open("%s/launch.%d.%s" % (T, n, e)).read()
e1 = dict(l.split("=", 1) for l in rd(1, "env").splitlines()); e2 = dict(l.split("=", 1) for l in rd(2, "env").splitlines())
assert e1["GRUESIGHT_ROLE"] == "player" and "GRUESIGHT_NOTE_SOURCE" not in e1 and e1["GRUESIGHT_MEMORY_WRITE"] == "off"
assert e2["GRUESIGHT_MODEL"] == "haiku", "a resume gets the declaration's model"
assert e2["GRUESIGHT_ROLE"] == "reflect" and e2["GRUESIGHT_NOTE_SOURCE"] == "reflection" and e2["GRUESIGHT_NOTEBOOK"] == ed + "/notebooks/ref-c1.jsonl" and e2["GRUESIGHT_BIN"] == e1["GRUESIGHT_BIN"]
assert rd(1, "flags") == rd(2, "flags") == "--output-format json\n" and rd(2, "turns").strip() == "6" and rd(2, "prompt") == open(here + "/note-methods/reflection.txt").read()
assert [json.loads(l)["tool"] for l in open(T + "/calls.2.log")] == ["list_notes", "save_note"]
EOF
# the arm's settings and its manifest must agree, before anything is spent: reflect-self settings with no method, and a method with settings that write no notes after the run
ctl; ARM2= POSTGUARD=$GUARD5 mknote nm2; relay; RC=$?
[ "$RC" = 2 ] && grep -q 'names no note_method' "$T/out.log" && [ "$(nrows)" = 0 ] && ! ls -d "$RUNS"/*-nm2-* > /dev/null 2>&1 || fail "reflect-self settings without a method: rc=$RC"
ctl; { POSTGUARD=$GUARD5 mkhead nm3; printf '[[arm]]\nid = "ref"\nconfig = "arms/r.toml"\nreaders = 1\nchains = 1\nwriters_per_chain = 2\nwriter_config = "arms/w.toml"\n%s\n' "$NM"; } > "$ST/experiment.toml"; relay; RC=$?
[ "$RC" = 2 ] && grep -q 'write no notes after the run' "$T/out.log" && [ "$(nrows)" = 0 ] || fail "a method with write-less settings: rc=$RC"
# a reader whose settings write notes is refused (readers never write), with or without a note method on its arm
ctl; SOLOCFG=arms/learn.toml mkone xr1; relay; RC=$?
grep -q "Killed" "$T/out.log" && fail "a refusal printed the lock holder's job line"
[ "$RC" = 2 ] && grep -q 'readers never write notes' "$T/out.log" && [ "$(nrows)" = 0 ] || fail "a reader that writes notes: rc=$RC"
ctl; RDCFG=arms/learn.toml POSTGUARD=$GUARD5 mknote xr2; relay; RC=$?
[ "$RC" = 2 ] && grep -q 'readers never write notes' "$T/out.log" || fail "a reader that writes notes in a note-method arm: rc=$RC"
# an unresolved reflect ceiling refuses a method (exit 2) unless RELAY_PILOT=1 (0.10)
ctl; mknote nm4; relay; RC=$?
[ "$RC" = 2 ] && grep -q 'reflect ceiling unresolved' "$T/out.log" && [ "$(nrows)" = 0 ] || fail "unresolved reflect ceiling: rc=$RC"
RELAY_PILOT=1 relay || fail "pilot run exited $?"; [ "$(nrows)" = 5 ] || fail "pilot run: $(nrows) rows"
# the reflection's own failures. A reflection that stops at its turn limit is its own failure value, recorded on the row; the relay goes on (the writer is replaced once, the chain ends)
ctl RMAX=1 RNOTES=0; POSTGUARD=$GUARD5 mknote nm5; relay; snap
pyc "$T/rows.jsonl" <<'EOF' || fail "reflection turn_cap checks"
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
w = [r for r in rows if r["role"] == "writer"]
assert all(r["note_failure"] == "turn_cap" and r["note_ok"] is False and r["note_launched"] is True for r in w), [(r["idx"], r.get("note_failure")) for r in w]
assert [(r["chain_try"], r["seq"], "replaces" in r) for r in w] == [(1, 1, False), (1, 1, True), (2, 1, True), (2, 1, True)], [(r["chain_try"], r["seq"], r.get("replaces")) for r in w]
assert w[1]["replaces"] == w[0]["idx"] and w[2]["replaces"] == w[1]["idx"] and w[3]["replaces"] == w[2]["idx"], "a second try stands in for the last row of the first try's slot"
EOF
grep -q 'ABORT' "$T/out.log" && fail "a reflection that hit its turn limit aborted the relay"
[ "$(sj nm5 short_chains)" = '["ref c1"]' ] || fail "short chain: $(sj nm5 short_chains)"
ctl RMODEL=claude-sonnet-5-5; POSTGUARD=$GUARD5 mknote rw2; relay; RC=$?; [ "$RC" = 3 ] && grep -q 'declared' "$T/out.log" || fail "reflect model guard: rc=$RC"
ctl RNOCOST=1; POSTGUARD=$GUARD5 mknote nm7; relay; RC=$?; [ "$RC" = 4 ] && grep -q 'note method' "$T/out.log" || fail "unknown reflect cost: rc=$RC"
ctl RCOST=0.5; POSTGUARD=$GUARD5 mknote nm8; relay; RC=$?; [ "$RC" = 4 ] || fail "reflect cost over the ceiling: rc=$RC"
echo "test_relay: case 5 ok"
fi

# 6) the leak check: a disguised run (a lexicon forbids a word the core showed) is INVALID_leak and the relay goes on; a clean lexicon passes
if want 6; then
GL=$T/qzv; mkdir -p "$GL/runs"; cp "$GAME/gruesight.toml" "$GL/gruesight.toml"
printf 'forbid = ["zzqq"]\n[[map]]\nfrom = "guard"\nto = "sentry"\n' > "$GL/runs/clean.toml"
printf 'forbid = ["coins"]\n[[map]]\nfrom = "guard"\nto = "sentry"\n' > "$GL/runs/dirty.toml"
CKC=$(mkck "$GL" "$GL/runs/clean.toml"); CKD=$(mkck "$GL" "$GL/runs/dirty.toml")
ctl; GAMEREL=../qzv CKRUN=$CKC mkone lk1; relay || fail "clean lexicon exited $?"; snap
[ "$(rf 0 status)" = ok ] && [ "$(rf 0 leak_hits)" = 0 ] || fail "clean lexicon: $(rf 0)"
ctl; GAMEREL=../qzv CKRUN=$CKD mkone lk2; relay; RC=$?; snap
[ "$(rf 0 status)" = INVALID_leak ] && [ "$(rf 0 leak_hits)" != 0 ] && grep -q 'LEAK in' "$T/out.log" || fail "leak: rc=$RC $(rf 0)"
pyc "$HERE/scripts/stage_c" "$T/rows.jsonl" <<'EOF' || fail "the one exclusion rule"
import json, sys
sys.path.insert(0, sys.argv[1])
import exp_verify
assert all(exp_verify.excluded(json.loads(l), {}) == "invalid" for l in open(sys.argv[2]))
EOF
echo "test_relay: case 6 ok"
fi

# 7) the launcher: the profile's run-child.sh gives each role its tools, the turn cap as --max-turns and a tool timeout computed by the binary
if want 7; then
R=$(ls -d "$RUNS"/*-st1-none-* 2> /dev/null | head -1); [ -n "$R" ] || R=$(ls -d "$RUNS"/*-* | head -1)
FB=$T/fakebin; mkdir -p "$FB"; printf '#!/bin/sh\nprintf "%%s\\n" "$@" > "%s/claude.argv"\nprintf "%%s\\n" "$MCP_TOOL_TIMEOUT" > "%s/claude.timeout"\n' "$T" "$T" > "$FB/claude"; chmod +x "$FB/claude"
RC1=$HERE/players/claude-mcp/run-child.sh
launch() { env PATH="$FB:$PATH" GRUESIGHT_BIN="$RB" GRUESIGHT_RUN="$R" GRUESIGHT_MODEL=haiku "$@" "$RC1" 18 PROMPT --output-format json; tr '\n' ' ' < "$T/claude.argv"; }
tools_of() { launch "$@" | sed 's/.*--tools \([^ ]*\) .*/\1/'; }
P=mcp__gruesight__
[ "$(tools_of GRUESIGHT_ROLE=player)" = "${P}step,${P}look,${P}help" ] || fail "player without a notebook: $(tools_of GRUESIGHT_ROLE=player)"
[ "$(tools_of GRUESIGHT_ROLE=player GRUESIGHT_NOTEBOOK=/x GRUESIGHT_MEMORY_WRITE=off)" = "${P}step,${P}look,${P}help,${P}list_notes" ] || fail "player, notes read only"
[ "$(tools_of GRUESIGHT_ROLE=player GRUESIGHT_NOTEBOOK=/x GRUESIGHT_MEMORY_WRITE=free)" = "${P}step,${P}look,${P}help,${P}list_notes,${P}save_note,${P}replace_note" ] || fail "player with notes"
[ "$(tools_of GRUESIGHT_ROLE=reflect GRUESIGHT_NOTEBOOK=/x)" = "${P}list_notes,${P}save_note,${P}replace_note" ] || fail "reflect role"
launch GRUESIGHT_ROLE=player | grep -q -e '--max-turns 18 ' || fail "max turns"
launch GRUESIGHT_ROLE=player | grep -q -e '--model haiku ' || fail "the player's argv carries --model <guards.model>"
[ "$(cat "$T/claude.timeout")" = "$("$RB" mcp-timeouts "$R")" ] || fail "the tool timeout is the binary's"
env PATH="$FB:$PATH" GRUESIGHT_BIN="$RB" GRUESIGHT_RUN="$R" GRUESIGHT_MODEL=haiku MCP_TOOL_TIMEOUT=1000 "$RC1" 18 PROMPT > /dev/null 2>&1 && fail "a too-small MCP_TOOL_TIMEOUT was accepted"
launch RUN_MODE=writer | grep -q -e '--model haiku ' || fail "the writer's argv carries its model"
rm -f "$T/claude.argv"; env PATH="$FB:$PATH" GRUESIGHT_BIN="$RB" GRUESIGHT_RUN="$R" "$RC1" 18 PROMPT > /dev/null 2>&1 && fail "a launch with no model was accepted"
[ ! -e "$T/claude.argv" ] || fail "claude ran with no model"

echo "test_relay: case 7 ok"
fi

# 8) the plumbing case (docs/study-gates.md section 7): the operator's command, `plumbing_run.sh`, derives the `plumbing = true` twin of a real manifest, runs it through the whole
# relay on the mock game with the stub child and turns that sealed, complete run into the real manifest's plumbing record; then the real manifest freezes. A copy of the code and its own
# git repository stand in for the checkout (the freeze pins files and wants them committed).
if want 8; then
PR=$T/plumb-repo; mkdir -p "$PR/players" "$PR/tests" "$PR/st/arms"   # st: the real manifest's directory (its freeze.json sits beside it)
cp -R "$HERE/scripts" "$HERE/schema" "$HERE/note-methods" "$PR/"; cp -R "$HERE/players/claude" "$HERE/players/claude-mcp" "$PR/players/"; cp "$HERE/tests/mock_adapter.py" "$PR/tests/"
find "$PR" \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +; rm -f "$PR"/scripts/stage_c/*.pyc
printf 'preset = "read"\n' > "$PR/st/arms/read.toml"; printf 'preset = "learn-free"\n' > "$PR/st/arms/learn.toml"
pyc "$HERE/scripts/stage_c" "$PR/st" <<'EOF2' || fail "plumbing fixture files"
import hashlib, json, sys
sys.path.insert(0, sys.argv[1])
import conftest   # the fixture world's prereg, checks (with the rehearsal hook) and [rehearsal] table
base = json.dumps({"runs": [{"steps": 8, "ticks": 1000 + 10 * i, "deaths": i % 2, "episodes": 1 + i % 2, "end_reason": "step_budget"} for i in range(10)]})
st = sys.argv[2]
open(st + "/prereg.md", "w").write(conftest.PREREG)
open(st + "/prereg_checks.py", "w").write(conftest.CHECKS)
open(st + "/base-rate.json", "w").write(base)
open(st + "/rehearsal.part", "w").write(conftest.REHEARSAL % hashlib.sha256(base.encode()).hexdigest())
EOF2
{ printf 'name = "real"\ngame = "../../game"\nbinary_pin = "%s"\ncap_usd = 5.0\nseed_order = 1\nstep_budget = 8\nprereg = "prereg.md"\n' "$PIN"
  printf '[guards]\nsession_ceiling_usd = 0.2\nmodel = "haiku"\n[[checkpoint]]\nid = "L"\nrun = "%s"\ntick = %s\n[[arm]]\nid = "none"\nconfig = "arms/read.toml"\nreaders = 2\n' "$CK" "$CKTICK"
  printf '[[arm]]\nid = "ref"\nconfig = "arms/read.toml"\nreaders = 2\nchains = 1\nwriters_per_chain = 2\nwriter_config = "arms/learn.toml"\n'
  cat "$PR/st/rehearsal.part"; } > "$PR/st/real.toml"; rm "$PR/st/rehearsal.part"
cgit() { git -C "$PR" -c core.hooksPath=/dev/null -c user.email=t@t -c user.name=t -c commit.gpgsign=false "$@"; }
git -C "$PR" init -q && git -C "$PR" add -A && cgit commit -q -m fixture || fail "plumbing fixture commit"
PEX() { GRUESIGHT_BIN=$RB "$PY" -I "$PR/scripts/stage_c/experiment.py" "$@"; }
# the real manifest cannot freeze yet (no rehearsal and no plumbing record)
PEX freeze "$PR/st/real.toml" > "$T/out.log" 2>&1 && fail "the real manifest froze without a plumbing record"
grep -q 'plumbing.json' "$T/out.log" || fail "the refusal does not name the plumbing record: $(cat "$T/out.log")"
ctl   # the stub is told nothing here: plumbing_run.sh makes its own stub and control file
"$PR/scripts/stage_c/plumbing_run.sh" --keep "$PR/st/real.toml" > "$T/out.log" 2>&1 || fail "the plumbing run exited $?"
[ -f "$PR/st/plumbing.json" ] || fail "no plumbing.json"
K=$(sed -n 's/^plumbing: scratch kept at \([^ ]*\) .*/\1/p' "$T/out.log"); [ -d "$K/ws" ] || fail "no kept scratch directory in: $(cat "$T/out.log")"
TWIN=$K/repo/stp/plumbing.toml
[ "$(GRUESIGHT_WORKSPACE=$K/ws "$PY" -I "$PR/scripts/stage_c/relay_lib.py" rows "$TWIN" | wc -l | tr -d ' ')" = 6 ] || fail "the plumbing run did not play its whole plan"
GRUESIGHT_WORKSPACE=$K/ws "$PY" -I "$PR/scripts/stage_c/experiment.py" verify "$TWIN" > /dev/null || fail "verify says the plumbing ledger is not complete"
GRUESIGHT_WORKSPACE=$K/ws "$PY" -I "$PR/scripts/stage_c/experiment_analyze.py" "$TWIN" > /dev/null 2> "$T/analyse.err" && fail "analyse accepted a plumbing experiment"
grep -q 'plumbing' "$T/analyse.err" || fail "analyse refused for another reason: $(cat "$T/analyse.err")"
[ ! -e "$K/ws/experiments/game/real-plumbing/rejected.jsonl" ] || fail "the plumbing run has rejected lines"
rm -rf "$K"
# nothing but plumbing.json was written beside the real manifest, and the record is the real manifest's
[ "$(LC_ALL=C ls "$PR/st" | tr '\n' ' ')" = "arms base-rate.json plumbing.json prereg.md prereg_checks.py real.toml " ] || fail "files beside the real manifest: $(ls "$PR/st")"
# the toy checks of this fixture reject at any rate, so the rehearsal runs with small counts and no pass band (as the unit tests' fast_rehearsal does); the freeze reads the same constants
RELAXED='import sys; sys.path.insert(0, sys.argv[1]); import experiment, exp_rehearsal, exp_gates, exp_runstore
exp_rehearsal.SIMS = {"sharp_null": 60, "weak_null": 60, "effect": 60}; exp_rehearsal.FPR_BAND = (0.0, 1.0); exp_rehearsal.CLEAR_NULL_MAX = 1.0
exp = experiment.load(sys.argv[2])'
GRUESIGHT_BIN=$RB "$PY" -I -c "$RELAXED
rec = exp_rehearsal.rehearse(exp, exp_runstore.resolve_bin(exp)); assert rec['passed'], rec['problems']; exp_rehearsal.write_record(exp, rec)" "$PR/scripts/stage_c" "$PR/st/real.toml" > "$T/rehearse.log" 2>&1 || fail "the rehearsal did not pass: $(tail -5 "$T/rehearse.log")"
git -C "$PR" add -A && cgit commit -q -m "records" || fail "records commit"
GRUESIGHT_BIN=$RB "$PY" -I -c "$RELAXED
exp_gates.freeze(exp, exp_runstore.resolve_bin(exp))" "$PR/scripts/stage_c" "$PR/st/real.toml" > "$T/out.log" 2>&1 || fail "the real manifest does not freeze with its plumbing record: $(cat "$T/out.log")"
[ -f "$PR/st/freeze.json" ] || fail "no freeze.json"
echo "test_relay: case 8 ok"
fi

# 9) a session's cost is never lost (item 3), and a relay killed mid-session is picked up on the next start (item 9). A binary wrapper fails the n-th call of one subcommand when $T/wrapfail
# says so ("sub:n"; each play launch of the stub resets the count and sets the file from its control line WRAPFAIL), so the relay can be made to fail after the child has run.
if want 9; then
WRAP=$T/wrapbin
printf '#!/bin/sh\nF=%s/wrapfail\nif [ -f "$F" ]; then IFS=: read -r sub n < "$F"; if [ "$1" = "$sub" ]; then c=$(( $(cat %s/wrapcount 2>/dev/null || echo 0) + 1 )); echo $c > %s/wrapcount; [ "$c" = "$n" ] && { echo "wrapper: injected failure of $sub" >&2; exit 1; }; fi; fi\nexec %s "$@"\n' "$T" "$T" "$T" "$RB" > "$WRAP"; chmod +x "$WRAP"
WPIN=$(shasum -a 256 "$WRAP" | cut -c1-16)
wone() { local n=$1; shift; ctl "$@"; PINOVERRIDE=$WPIN mkone "$n"; RELAY_SRC_BIN=$WRAP relay; RC=$?; snap; }   # a one-run experiment through the wrapper
total() { "$PY" -I "$HERE/scripts/stage_c/relay_lib.py" total "$ST/experiment.toml" 2> /dev/null; }
# rejcheck NAME COST|none: exactly one rejected line, for plan index 1 and the run the relay forked, with that cost (none = no cost key: unknown)
rejcheck() {
  local run; run=$(ls -d "$RUNS"/*-"$1"-* 2> /dev/null | head -1); [ -n "$run" ] || fail "$1: no run directory"
  rej "$1" > "$T/rej.jsonl"
  pyc "$run" "$2" "$T/rej.jsonl" "${3:-lost_session}" <<'EOF' || fail "$1: the rejected line"
import json, sys
run, cost, f, status = sys.argv[1:]
lines = [json.loads(l) for l in open(f) if l.strip()]
assert len(lines) == 1, lines
r = lines[0]["row"]
assert r["plan_idx"] == 1 and r["run_id"] == open(run + "/run.id").read().strip() and r["status"] == status, r
assert ("cost" not in r) if cost == "none" else abs(r["cost"] - float(cost)) < 1e-9, r
EOF
}
# a failure at export, after the child ran: the child's cost (0.03) is on the books, once, and the relay does not replay the index
wone ex1 WRAPFAIL=export:1
[ "$RC" = 2 ] && [ "$(nrows)" = 0 ] && [ "$(nrej ex1)" = 1 ] && grep -q 'export of' "$T/out.log" || fail "export failure: rc=$RC rej=$(nrej ex1)"
rejcheck ex1 0.03; [ "$(total)" = 0.03 ] || fail "total after a lost session at export: $(total)"
RELAY_SRC_BIN=$WRAP relay; RC=$?
[ "$RC" = 2 ] && [ "$(nrej ex1)" = 1 ] && grep -q 'was cut short before its row' "$T/out.log" && [ "$(ls -d "$RUNS"/*-ex1-* | wc -l | tr -d ' ')" = 1 ] || fail "the lost index was replayed or the line doubled: rc=$RC rej=$(nrej ex1)"
# a failure inside the note method (its scratch directory is taken): one line with the child's cost
ctl POISON_SCRATCH=1 RNOTES=1; PINOVERRIDE=$WPIN POSTGUARD=$GUARD5 mknote nm9; RELAY_SRC_BIN=$WRAP relay; RC=$?
[ "$RC" = 2 ] && [ "$(nrej nm9)" = 1 ] && grep -q 'could not run' "$T/out.log" || fail "note-method failure: rc=$RC rej=$(nrej nm9)"
rejcheck nm9 0.03
# a failure at close: a child that gave up (the run is still open) and a binary that cannot close it
wone cl1 EARLY=2 WRAPFAIL=close:1
[ "$RC" = 2 ] && [ "$(nrows)" = 0 ] && [ "$(nrej cl1)" = 1 ] && grep -q 'cannot close' "$T/out.log" || fail "close failure: rc=$RC"
rejcheck cl1 0.03
# run-counts failing for any reason but "the run is still open" (exit 3) is an error of its own: the relay does not try to close the run, and the session is on the books once
wone rc1 WRAPFAIL=run-counts:1
RC1=$(ls -d "$RUNS"/*-rc1-* | head -1)
[ "$RC" = 2 ] && [ "$(nrows)" = 0 ] && [ "$(nrej rc1)" = 1 ] && grep -q 'cannot read the counts' "$T/out.log" && [ ! -e "$RC1/cycle/close.log" ] || fail "run-counts failing: rc=$RC rej=$(nrej rc1)"
rejcheck rc1 0.03
# the trace check cannot read the run: an error of its own too, not a run with a bad trace
wone tc1 WRAPFAIL=run-counts:2
[ "$RC" = 2 ] && [ "$(nrows)" = 0 ] && [ "$(nrej tc1)" = 1 ] && grep -q 'cannot check the trace' "$T/out.log" || fail "trace check failing: rc=$RC rej=$(nrej tc1)"
# the layer's own reject path is not doubled: a row the layer refuses (its run-counts call fails) is ONE rejected line, written by the layer
wone rw1 WRAPFAIL=run-counts:3
[ "$RC" = 2 ] && [ "$(nrows)" = 0 ] && [ "$(nrej rw1)" = 1 ] && grep -q 'cannot write the ledger row' "$T/out.log" || fail "lib row failure: rc=$RC rej=$(nrej rw1)"
rejcheck rw1 0.03 ok   # the layer's own line: the row it refused (status ok, the cost the child reported), not a second line from the trap
# signals mid-session: the relay in its own process group; HOLD keeps the stub child in the session until the test signals
sigrun() {   # sigrun NAME MODE SIGNAL: MODE one = the relay alone (bash runs its trap when the child has finished), group = the whole process group (the child dies too)
  ctl HOLD=2; mkone "$1"; rm -f "$T/holding"
  pyc "$2" "$3" "$T" "$HERE/scripts/stage_c/relay.sh" "$ST/experiment.toml" <<'EOF'
import os, signal, subprocess, sys, time
mode, sig, T, relay, man = sys.argv[1:]
p = subprocess.Popen([relay, "--experiment", man], stdout=open(T + "/out.log", "w"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
for _ in range(900):
    if os.path.exists(T + "/holding"):
        break
    time.sleep(0.1)
else:
    os.killpg(p.pid, signal.SIGKILL)
    sys.exit("the stub never held")
s = getattr(signal, sig)
os.killpg(p.pid, s) if mode == "group" else os.kill(p.pid, s)
try:
    p.wait(timeout=180)
except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGKILL)
    sys.exit("the relay did not exit")
print(p.returncode)
EOF
}
RC=$(sigrun sg1 one SIGTERM); snap
[ "$RC" = 143 ] && [ "$(nrows)" = 0 ] && [ "$(nrej sg1)" = 1 ] || fail "SIGTERM to the relay alone: rc=$RC rej=$(nrej sg1) $(tail -3 "$T/out.log")"
rejcheck sg1 0.03; [ "$(total)" = 0.03 ] || fail "total after SIGTERM: $(total)"
RC=$(sigrun sg2 group SIGTERM)
[ "$RC" = 143 ] && [ "$(nrej sg2)" = 1 ] || fail "SIGTERM to the group: rc=$RC rej=$(nrej sg2)"
rejcheck sg2 none; total > /dev/null && fail "the cost of a session killed mid-play is unknown: total must fail closed"
RC=$(sigrun sg3 group SIGINT)
[ "$RC" = 130 ] && [ "$(nrej sg3)" = 1 ] || fail "SIGINT to the group: rc=$RC rej=$(nrej sg3)"
rejcheck sg3 none
# SIGKILL cannot be handled: nothing is recorded, and the next start turns the leftover run into one rejected line (cost unknown) and stops with the index not replayed
RC=$(sigrun sg4 group SIGKILL)
[ "$RC" = -9 ] && [ "$(nrej sg4)" = 0 ] || fail "SIGKILL: rc=$RC rej=$(nrej sg4)"
LEFT=$(ls -d "$RUNS"/*-sg4-* | head -1); [ -f "$LEFT/cycle/relay.launched" ] || fail "no launch marker in the leftover run"
ctl; relay; RC=$?   # exit 4: the unknown cost makes `total` fail closed, so the cap is unchecked and nothing more is spent
[ "$RC" = 4 ] && [ "$(nrej sg4)" = 1 ] && grep -q 'found the cut-short session 1' "$T/out.log" && "$RB" run-counts "$LEFT" --json > /dev/null 2>&1 && [ "$(ls -d "$RUNS"/*-sg4-* | wc -l | tr -d ' ')" = 1 ] || fail "recovery of a SIGKILLed relay: rc=$RC rej=$(nrej sg4) $(tail -3 "$T/out.log")"
rejcheck sg4 none
ctl; relay; [ "$(nrej sg4)" = 1 ] || fail "a second start recorded the leftover again"
# a session cut short BEFORE its child was launched spent nothing: the next start removes its run directory and plays the index
ctl; PINOVERRIDE=$WPIN mkone ul1; printf 'prompt:1\n' > "$T/wrapfail"; rm -f "$T/wrapcount"; RELAY_SRC_BIN=$WRAP relay; RC=$?
[ "$RC" = 2 ] && [ "$(nrej ul1)" = 0 ] && grep -q 'cannot build the prompt' "$T/out.log" && [ "$(ls -d "$RUNS"/*-ul1-* | wc -l | tr -d ' ')" = 1 ] || fail "a failure before the launch: rc=$RC"
rm -f "$T/wrapfail" "$T/wrapcount"; RELAY_SRC_BIN=$WRAP relay; RC=$?; snap
[ "$RC" = 0 ] && [ "$(nrej ul1)" = 0 ] && [ "$(nrows)" = 1 ] && grep -q 'nothing was spent' "$T/out.log" || fail "an unlaunched leftover: rc=$RC rows=$(nrows)"
echo "test_relay: case 9 ok"
fi

# 10) a child result the relay cannot read, a child that exits non-zero with a success result, and the probe path
if want 10; then
# the result JSON is unreadable while the run is still open (the child gave up): the relay closes the run itself, the row cannot be written (no model, so exit 3), and the layer's
# rejected line is the one record of the session
one ur EARLY=2 BADJSON=1
UR=$(ls -d "$RUNS"/*-ur-* | head -1)
[ "$RC" = 3 ] && [ "$(nrows)" = 0 ] && [ "$(sj ur rejected)" = 1 ] && "$RB" run-counts "$UR" --json > /dev/null 2>&1 && grep -q 'unknown_model' "$T/out.log" || fail "an unreadable result with the run open: rc=$RC"
# with a note method configured the exit status is the same (3 with no model, 4 with a model and no cost), the note method never runs and the session is on the books once
ctl BADJSON=1; POSTGUARD=$GUARD5 mknote ur2; relay; RC=$?
[ "$RC" = 3 ] && [ "$(sj ur2 rejected)" = 1 ] && [ ! -d "$(EXPDIR ur2)/calls" ] || fail "an unreadable result with a note method: rc=$RC"
ctl COST=; POSTGUARD=$GUARD5 mknote ur3; relay; RC=$?
[ "$RC" = 4 ] && [ "$(sj ur3 rejected)" = 1 ] && [ ! -d "$(EXPDIR ur3)/calls" ] || fail "a result with no cost and a note method: rc=$RC"
# a child that exits non-zero but whose result says success: the relay reads the result, not the exit status, so this is the normal row
one nz EXITRC=1
[ "$RC" = 0 ] && [ "$(nrows)" = 1 ] && [ "$(rf 0 status)" = ok ] && [ "$(rf 0 cost)" = 0.03 ] || fail "a non-zero exit with a success result: rc=$RC"
# the probe path: a test-only probe declaration (tests/fixtures/relay/probes) in a copy of the code that has a probes/ directory; the row carries the probe's fields
PR2=$T/probe-repo; mkdir -p "$PR2/players" "$PR2/probes"
cp -R "$HERE/scripts" "$HERE/schema" "$HERE/note-methods" "$PR2/"; cp -R "$HERE/players/claude" "$HERE/players/claude-mcp" "$PR2/players/"; cp "$HERE"/tests/fixtures/relay/probes/* "$PR2/probes/"
find "$PR2" \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
git -C "$PR2" init -q && git -C "$PR2" add -A && git -C "$PR2" -c core.hooksPath=/dev/null -c user.email=t@t -c user.name=t -c commit.gpgsign=false commit -q -m fixture || fail "probe fixture commit"   # the relay pins the binary against a commit
ctl; ARM1='probe = "ptest"' mkone pr; "$PR2/scripts/stage_c/relay.sh" --experiment "$ST/experiment.toml" > "$T/out.log" 2>&1; RC=$?
"$PY" -I "$PR2/scripts/stage_c/relay_lib.py" rows "$ST/experiment.toml" > "$T/rows.jsonl"   # the copy's own reader: only it knows the probe declaration
[ "$RC" = 0 ] && [ "$(wc -l < "$T/rows.jsonl" | tr -d ' ')" = 1 ] || fail "the probe path: rc=$RC $(tail -3 "$T/out.log")"
pyc "$T/rows.jsonl" <<'EOF' || fail "the probe's row fields"
import json, sys
r = json.loads(open(sys.argv[1]).readline())
assert r["probe"] == "ptest" and r["probe_ok"] is True and r["probe_cost"] == 0 and len(r["probe_out_sha256"]) == 64 and r["status"] == "ok", r
EOF
echo "test_relay: case 10 ok"
fi

# 11) the plumbing run for manifests of other plan shapes: one arm of readers only, and two arms with a chain, writers, a note method and a run setting. Each real manifest (exploratory = false,
# never frozen here) gets its twin through the real relay and a plumbing record beside it, and nothing else is written there. A binary that is not the manifest's pin and a relay that
# refuses are failures with a reason.
if want 11; then
plumb() { "$HERE/scripts/stage_c/plumbing_run.sh" "$ST/experiment.toml" > "$T/out.log" 2>&1; }
ctl; EXPL=false mkone pl1; ls "$ST" > "$T/before"; plumb || fail "plumbing run of one reader arm exited $?"
[ -f "$ST/plumbing.json" ] && grep -q '"run_experiment":"game/pl1-plumbing"' "$ST/plumbing.json" && grep -q 'verify says complete' "$T/out.log" || fail "one reader arm: $(cat "$T/out.log")"
[ "$(ls "$ST" | grep -vx -e plumbing.json | diff - "$T/before" > /dev/null && echo same)" = same ] || fail "the plumbing run wrote beside the manifest: $(ls "$ST")"
grep -q '1 arms, 1 runs (0 writers, 1 readers)' "$T/out.log" || fail "one reader arm, the plan it ran: $(cat "$T/out.log")"
rm -f "$ST/plumbing.json"
ctl; EXPL=false POSTGUARD=$GUARD5 ARM2="$NM"$'\n''budget_shown = "every_step"'$'\n''turn_cap = 30' mknote pl2; plumb || fail "plumbing run of a chain with a note method exited $?"
grep -q '"run_experiment":"game/pl2-plumbing"' "$ST/plumbing.json" && grep -q '2 arms, 5 runs (2 writers, 3 readers), note methods \[.reflection.\]' "$T/out.log" || fail "chain and note method: $(cat "$T/out.log")"
rm -f "$ST/plumbing.json"
# the binary the manifest pins is not the one in hand: refused before anything is built
ctl; PINOVERRIDE=deadbeefdeadbeef EXPL=false mkone pl3; plumb; RC=$?
[ "$RC" = 1 ] && grep -q 'binary_pin' "$T/out.log" && [ ! -e "$ST/plumbing.json" ] || fail "a binary that is not the pin: rc=$RC $(cat "$T/out.log")"
# the relay refuses the twin (a manifest with no step budget): the reason is printed and no record is written
ctl; SB= EXPL=false mkone pl4; plumb; RC=$?
[ "$RC" = 1 ] && grep -q 'no step_budget' "$T/out.log" && [ ! -e "$ST/plumbing.json" ] || fail "a failing relay run: rc=$RC $(cat "$T/out.log")"
# an exploratory manifest needs no record
ctl; mkone pl5; plumb; RC=$?
[ "$RC" = 1 ] && grep -q 'exploratory' "$T/out.log" && [ ! -e "$ST/plumbing.json" ] || fail "an exploratory manifest: rc=$RC $(cat "$T/out.log")"
# the stub answers a note method's fresh `ask` call (RUN_MODE=writer) with a result the harness can read: the model it was asked for and a cost of its own
ctl; W=$(env -i PATH="$PATH" HOME="$HOME" RUN_MODE=writer GRUESIGHT_MODEL=haiku "$STUB" 1 "write a note" --output-format json) || fail "the stub's ask call exited $?"
echo "$W" > "$T/ask.json"; [ "$("$PY" -I "$HERE/scripts/stage_c/relay_lib.py" cost "$T/ask.json")" = 0.02 ] && [ "$("$PY" -I "$HERE/scripts/stage_c/relay_lib.py" models "$T/ask.json")" = claude-haiku-5-5 ] || fail "the stub's ask result: $W"
echo "test_relay: case 11 ok"
fi

# 12) one relay per experiment (item 2b): a second relay is refused while the first runs; after the first is killed with SIGKILL the next start recovers its session
if want 12; then
ctl HOLD=30; mkone lk1; rm -f "$T/holding"   # the stub holds the first relay in its session; the test kills it after the second relay was refused
OUT12=$(pyc "$T" "$HERE/scripts/stage_c/relay.sh" "$ST/experiment.toml" <<'EOF'
import os, signal, subprocess, sys, time
T, relay, man = sys.argv[1:]
p = subprocess.Popen([relay, "--experiment", man], stdout=open(T + "/out1.log", "w"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
for _ in range(900):
    if os.path.exists(T + "/holding"):
        break
    time.sleep(0.1)
else:
    os.killpg(p.pid, signal.SIGKILL)
    sys.exit("the stub never held")
second = subprocess.run([relay, "--experiment", man], stdout=open(T + "/out.log", "w"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
os.killpg(p.pid, signal.SIGKILL)
p.wait()
print(second.returncode, p.pid)
EOF
)
read -r RC2 PID1 <<< "$OUT12"
[ "$RC2" = 2 ] && grep -q "another relay (pid $PID1) is running this experiment" "$T/out.log" && [ "$(ls -d "$RUNS"/*-lk1-* | wc -l | tr -d ' ')" = 1 ] || fail "a second relay while the first runs: rc=$RC2 $(cat "$T/out.log")"
grep -q "another relay (pid $PID1)" "$(EXPDIR lk1)/relay.log" || fail "the refusal is not in relay.log"
[ "$(nrej lk1)" = 0 ] || fail "the refused relay touched the books"
ctl; relay; RC=$?   # the first relay is dead (SIGKILL): this start takes the lock and recovers its session (cost unknown, so exit 4, as in case 9)
[ "$RC" = 4 ] && grep -q 'found the cut-short session 1' "$T/out.log" && [ "$(nrej lk1)" = 1 ] || fail "the start after a killed relay: rc=$RC $(tail -3 "$T/out.log")"
# the lock is released when the relay ends: a following start is not refused (it plays nothing: the unknown cost stops it again, exit 4)
relay; RC=$?; grep -q 'another relay' "$T/out.log" && fail "a finished relay left its lock"
echo "test_relay: case 12 ok"
fi

# 13) plan shapes the other cases do not cover, plumbing-run end to end: a chain with ONE writer (it ends with fewer than two notes, so the relay plays its replacement chain), a transfer arm
# (notebooks_from), three checkpoints (blind, told, assisted: a fork cannot change them) and the `told` and `assisted` presets on the mock game
if want 13; then
CK2=$(CKFLAGS="--facts experience,told" mkck "$GAME"); CK3=$(CKFLAGS="--mode assisted --facts experience,told" mkck "$GAME")   # a fork cannot loosen its checkpoint's facts or change its mode
printf 'preset = "told"\n' > "$ST/arms/told.toml"; printf 'preset = "assisted"\n' > "$ST/arms/assisted.toml"
{ EXPL=false mkhead pl6; printf '[[checkpoint]]\nid = "ck2"\nrun = "%s"\ntick = %s\n[[checkpoint]]\nid = "ck3"\nrun = "%s"\ntick = %s\n' "$CK2" "$CKTICK" "$CK3" "$CKTICK"
  printf '[[arm]]\nid = "told"\nconfig = "arms/told.toml"\nreaders = 1\ncheckpoint = "ck2"\n[[arm]]\nid = "asst"\nconfig = "arms/assisted.toml"\nreaders = 1\ncheckpoint = "ck3"\n'
  printf '[[arm]]\nid = "ref"\nconfig = "arms/r.toml"\nreaders = 1\nchains = 1\nwriters_per_chain = 1\nwriter_config = "arms/w.toml"\n[[arm]]\nid = "xfer"\nconfig = "arms/r.toml"\nreaders = 1\nnotebooks_from = "ref"\n'; } > "$ST/experiment.toml"
ctl; "$HERE/scripts/stage_c/plumbing_run.sh" --keep "$ST/experiment.toml" > "$T/out.log" 2>&1 || fail "plumbing run of the mixed shape exited $?"
K=$(sed -n 's/^plumbing: scratch kept at \([^ ]*\) .*/\1/p' "$T/out.log"); [ -d "$K/ws" ] || fail "no kept scratch directory in: $(cat "$T/out.log")"
grep -q 'one replacement chain' "$K/relay.out" && grep -q '5 runs (1 writers, 4 readers)' "$T/out.log" || fail "the replacement chain was not played: $(cat "$T/out.log")"
[ -f "$ST/plumbing.json" ] || fail "no plumbing.json for the mixed shape"
[ "$(GRUESIGHT_WORKSPACE=$K/ws "$PY" -I "$K/repo/scripts/stage_c/relay_lib.py" rows "$K/repo/stp/plumbing.toml" | wc -l | tr -d ' ')" = 6 ] || fail "the twin's ledger does not hold the plan and its replacement writer"
GRUESIGHT_WORKSPACE=$K/ws GRUESIGHT_BIN=$RB "$PY" -I "$K/repo/scripts/stage_c/experiment.py" verify "$K/repo/stp/plumbing.toml" | grep -q '"verdict": "complete"' || fail "the twin is not complete"
rm -rf "$K" "$ST/plumbing.json"
echo "test_relay: case 13 ok"
fi

# 14) a disguise named by the arm config: the config sits in a subfolder and names its lexicon (and a notebook) by a path relative to it. The relay hands the binary a rewritten copy of the config
# in its scratch folder, so the relative paths must still resolve from the ORIGINAL config's folder. The checkpoint is plain (a checkpoint is not disguised); the disguise comes from the arm.
if want 14; then
GX=$T/lxg; mkdir -p "$GX/runs"; cp "$GAME/gruesight.toml" "$GX/gruesight.toml"
printf 'forbid = ["zzqq"]\n[[map]]\nfrom = "guard"\nto = "sentry"\n' > "$GX/runs/lex.toml"
mkdir -p "$ST/arms/sub"; printf 'preset = "read"\n[lexicon]\nfile = "../../../lxg/runs/lex.toml"\n[memory]\nnotebook = "../../../lxg/runs/nb-arm.jsonl"\n' > "$ST/arms/sub/lex.toml"
CKX=$(mkck "$GX"); ctl; GAMEREL=../lxg CKRUN=$CKX SOLOCFG=arms/sub/lex.toml mkone lx1; relay; RC=$?; snap
[ "$RC" = 0 ] && [ "$(rf 0 status)" = ok ] && [ "$(rf 0 leak_hits)" = 0 ] || fail "lexicon arm: rc=$RC $(rf 0)"
R=$(ls -d "$GX"/runs/*-lx1-solo-001); grep -q 'sha256' "$R/trace.jsonl" && [ -f "$R/private/lexicon.toml" ] || fail "the run is not disguised (no lexicon copy in $R)"
grep -q '"state": "complete"' "$(EXPDIR lx1 lxg)/status.json" && [ -s "$R/cycle/replay.log" ] && grep -q '"hits"' "$R/cycle/leak.json" || fail "the disguised run's replay or leak check: $(rf 0)"
grep -q '/scratch/' "$R/trace.jsonl" && fail "a scratch path reached the run header"
grep -q 'nb-arm.jsonl' "$R/trace.jsonl" || fail "the config's notebook key did not resolve to the arm's own path"
echo "test_relay: case 14 ok"
fi

# 15) player choice from the manifest: a tool-loop (openrouter :free and local Ollama) and a codex manifest, each played by the stub through RELAY_CHILD (the launcher itself is not run). The row says who played
# (connector, provider, player_model, cost_basis) as the harness stamps it, the stub's env says what the launcher is handed (the key by name for openrouter only, never logged), the run's
# [store] transport follows the connector, the model rule is the connector's, and a result with no modelUsage aborts with exit 3.
if want 15; then
withplayer() { "$PY" -I -c 'import sys;p=sys.argv[1];t=open(p).read();open(p,"w").write(t.replace("[guards]", sys.argv[2]+"[guards]", 1))' "$ST/experiment.toml" "$1"; }
senv() { sed -n "s/^$2=//p" "$T/launch.$1.env"; }
LOOPOR=$'[player]\nconnector = "rig"\nprovider = "openrouter"\nmodel = "qwen/qwen3-coder:free"\n'
LOCALP=$'[player]\nconnector = "rig"\nprovider = "local"\nmodel = "llama3.2"\n'
CODEXP=$'[player]\nconnector = "codex-cli"\nmodel = "gpt-5"\nwall_secs = 90\n'
# a fake env first on PATH logs every argv it is given (the relay's `env -i ... launcher` included) before running the real one
mkdir -p "$T/fakebin"; printf '#!/bin/sh\necho "$0 $*" >> "%s/env.argv"\nexec /usr/bin/env "$@"\n' "$T" > "$T/fakebin/env"; chmod +x "$T/fakebin/env"
ctl MODEL=qwen/qwen3-coder; mkone tl; withplayer "$LOOPOR"; mkdir -p "$T/own tmp"; TMPDIR="$T/own tmp" PATH="$T/fakebin:$PATH" OPENROUTER_API_KEY=not-a-real-key-for-test relay; RC=$?; snap
[ -s "$T/env.argv" ] && [ -s "$T/child.argv" ] && ! grep -q not-a-real-key-for-test "$T/env.argv" "$T/child.argv" || fail "the key is in an argv (or the argv logs are empty)"
[ "$RC" = 0 ] && [ "$(rf 0 status)" = ok ] || fail "rig openrouter: rc=$RC $(rf 0)"
[ "$(senv 1 TMPDIR)" = "$T/own tmp" ] || fail "the caller's TMPDIR does not reach the launcher: $(senv 1 TMPDIR)"
pyc "$T/rows.jsonl" "$T/launch.1.env" <<'EOF' || fail "rig row checks"
import json, sys
r = json.loads(open(sys.argv[1]).readline())
assert (r["connector"], r["provider"], r["player_model"], r["cost_basis"], r["transport"]) == ("rig", "openrouter", "qwen/qwen3-coder:free", "reported", "tool_loop"), r
assert r["model"] == "qwen/qwen3-coder" and r["cost"] == 0.03 and r["status"] == "ok", "the echoed id has no :free, and the row says what the child reported"
assert len(r["run_config_sha256"]) == 64 and r["step_deadline_secs"] == 300 and r["rebuild_secs"] == 600 and r["preset"] == "read", r
env = dict(l.split("=", 1) for l in open(sys.argv[2]).read().splitlines())
assert env["GRUESIGHT_PROVIDER"] == "openrouter" and env["GRUESIGHT_MODEL"] == "qwen/qwen3-coder:free" and env["GRUESIGHT_MAX_COST_USD"] == "0.2" and env["GRUESIGHT_ALLOW_PAID"] == "", env
assert env["OPENROUTER_API_KEY"] == "not-a-real-key-for-test", "the key reaches the player by name"
EOF
! grep -rq not-a-real-key-for-test "$T/out.log" "$(EXPDIR tl)/relay.log" "$T/rows.jsonl" "$(EXPDIR tl)/status.json" || fail "the key was logged"
grep -q 'transport = "tool_loop"' "$(EXPDIR tl)"/scratch/*/run.toml || fail "the run config's transport is not tool_loop"
[ "$(cat "$T/launch.1.prompt")" = "Play as far as you can." ] || fail "the tool-loop prompt: $(cat "$T/launch.1.prompt")"
# local Ollama: no key is handed over even when the relay has one; the cost basis is local; the model rule ignores the :latest tag
ctl MODEL=llama3.2:latest; mkone ol; withplayer "$LOCALP"; OPENROUTER_API_KEY=not-a-real-key-for-test relay; RC=$?; snap
[ "$RC" = 0 ] && [ "$(rf 0 cost_basis)" = local ] && [ "$(rf 0 provider)" = local ] && [ "$(rf 0 player_model)" = llama3.2 ] && [ "$(rf 0 model)" = llama3.2:latest ] || fail "local: rc=$RC $(rf 0)"
[ -z "$(senv 1 OPENROUTER_API_KEY)" ] && [ "$(senv 1 GRUESIGHT_BASE_URL)" = http://localhost:11434/v1 ] && [ "$(senv 1 GRUESIGHT_PROVIDER)" = local ] || fail "local launcher env: $(cat "$T/launch.1.env")"
# a model that is a prefix of the echoed one is another model
ctl MODEL=llama3.2-vision; mkone ov; withplayer "$LOCALP"; relay; RC=$?; snap
[ "$RC" = 3 ] && [ "$(rf 0 status)" = INVALID_model ] || fail "llama3.2 must not match llama3.2-vision: rc=$RC"
# a result with no modelUsage: unknown_model, exit 3 (the player is unproven), for the tool loop and for codex alike
ctl MODEL=; mkone tn; withplayer "$LOCALP"; relay; RC=$?
[ "$RC" = 3 ] && grep -q unknown_model "$T/out.log" || fail "no modelUsage, tool-loop: rc=$RC"
# codex: a subscription (a cost of 0 is not money spent), the wall time reaches the launcher, and launcher_sha256 covers more than claude-mcp
ctl MODEL=gpt-5 COST=0; mkone cx; withplayer "$CODEXP"; relay; RC=$?; snap
[ "$RC" = 0 ] && [ "$(rf 0 status)" = ok ] && [ "$(rf 0 connector)" = codex-cli ] && [ "$(rf 0 provider)" = openai ] && [ "$(rf 0 player_model)" = gpt-5 ] && [ "$(rf 0 cost_basis)" = subscription ] && [ "$(rf 0 cost)" = 0 ] \
  && [ "$(rf 0 transport)" = mcp ] || fail "codex: rc=$RC $(rf 0)"
[ "$(senv 1 GRUESIGHT_WALL_SECS)" = 90 ] && [ -z "$(senv 1 OPENROUTER_API_KEY)" ] && [ "$(senv 1 GRUESIGHT_MODEL)" = gpt-5 ] || fail "codex launcher env"
[ "$(rf 0 launcher_sha256)" != "$("$PY" -I "$HERE/scripts/stage_c/relay_lib.py" dirsha "$HERE/players/claude-mcp")" ] || fail "launcher_sha256 does not cover the codex folder"
ctl MODEL= COST=0; mkone cn; withplayer "$CODEXP"; relay; RC=$?
[ "$RC" = 3 ] && grep -q unknown_model "$T/out.log" || fail "no modelUsage, codex: rc=$RC"
# a manifest the resolver refuses is refused before anything is forked (exit 2)
ctl; mkone bp; withplayer $'[player]\nconnector = "rig"\nprovider = "gemini"\nmodel = "g"\n'; relay; RC=$?
[ "$RC" = 2 ] && [ "$(nrows)" = 0 ] && ! ls -d "$RUNS"/*-bp-* > /dev/null 2>&1 || fail "a refused player table: rc=$RC"
echo "test_relay: case 15 ok"
fi

# 16) the same session through a real OpenTelemetry collector (skipped, and said so, when tools/otelcol/otelcol is not installed): the stub sends its events to it over HTTP as Claude Code
# does, for the player and for the note method, and nothing but what the collector wrote is there for the relay to read
if want 16; then
if [ -x "$HERE/tools/otelcol/otelcol" ]; then
cat > "$T/otelstub.sh" <<EOF
#!/bin/bash
"$STUB" "\$@"; rc=\$?
"$PY" -I - "\$GRUESIGHT_RUN" <<'PYEOF' >&2 || exit 9
import os, sys, urllib.request
f, note = (os.path.join(sys.argv[1], "cycle", n) for n in ("agent-otel.jsonl", "note-otel.jsonl"))
f = note if os.path.exists(note) else f   # in the note phase the player's file is the relay's own copy
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for line in open(f, "rb"):
    opener.open(urllib.request.Request("http://127.0.0.1:4318/v1/logs", line, {"Content-Type": "application/json"}), timeout=10).read()
os.remove(f)
PYEOF
exit \$rc
EOF
chmod +x "$T/otelstub.sh"
ctl RNOTES=1 RCOST=0.02; POSTGUARD=$GUARD5 mknote ot; RELAY_NO_OTEL= RELAY_CHILD=$T/otelstub.sh relay; RC=$?; snap
[ "$RC" = 0 ] && [ "$(sj ot state)" = complete ] || fail "a study with a real collector: rc=$RC"
pyc "$T/rows.jsonl" "$GRUESIGHT_WORKSPACE/gruesight.db" <<'EOF' || fail "turns through a real collector"
import json, sqlite3, sys
rows, c = [json.loads(l) for l in open(sys.argv[1])], sqlite3.connect(sys.argv[2])
assert len(rows) == 5 and all(r["status"] == "ok" for r in rows), [r["status"] for r in rows]
for r in rows:
    roles = {k: n for k, n in c.execute("SELECT role, count(*) FROM model_turns WHERE run_id = ? GROUP BY role", (r["run_id"],))}
    steps = c.execute("SELECT count(*) FROM turn_calls WHERE run_id = ? AND step_link = 'tool_use_id'", (r["run_id"],)).fetchone()[0]
    assert steps == r["steps"] and roles.get("player") and bool(roles.get("note_writer")) == (r["role"] == "writer"), (r["idx"], roles, steps)
EOF
echo "test_relay: case 16 ok"
else
echo "test_relay: case 16 SKIPPED: no collector at tools/otelcol/otelcol"
fi
fi

# 17) the LangChain player for real, not the stub (skipped, and said so, without its environment): the relay, its launcher, LangChain's loop and `gruesight mcp` play the mock game against a
# scripted model server. The budget closes the run, every step's turn is stored under its own call, the replay matches, and the row says who played.
if want 17; then
if [ -x "$HERE/.venv-langchain/bin/python" ]; then
printf '%s' '[{"text": "I look first.", "calls": [["look", {}]]}, {"calls": [["step", {"action": "hold right 4"}]]}, {"when": "Play is over", "text": "I ran into it.", "calls": [["save_note", {"text": "jump before the edge"}]]}, {"when": "noted", "text": "Done."}]' > "$T/model.json"
"$PY" -I "$HERE/players/langchain/fake_model.py" "$T/model.json" "$T/model.log" > "$T/model.port" & MODELPID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$T/model.port" ] && break; sleep 0.5; done
lcplayer() { "$PY" -I -c 'import sys;p=sys.argv[1];t=open(p).read();open(p,"w").write(t.replace("[guards]", sys.argv[2]+"[guards]", 1))' "$ST/experiment.toml" \
  "$(printf '[player]\nconnector = "langchain"\nprovider = "local"\nmodel = "scripted"\nbase_url = "http://127.0.0.1:%s/v1"\n' "$(cat "$T/model.port")")
"; }
ctl; mkone lc; lcplayer; RELAY_CHILD= relay; RC=$?; snap
[ "$RC" = 0 ] && [ "$(sj lc state)" = complete ] || fail "langchain: rc=$RC $(cat "$T/out.log")"
pyc "$T/rows.jsonl" "$GRUESIGHT_WORKSPACE/gruesight.db" "$T/model.log" <<'EOF' || fail "langchain row and turns"
import json, sqlite3, sys
r, c = json.loads(open(sys.argv[1]).readline()), sqlite3.connect(sys.argv[2])
assert (r["status"], r["connector"], r["provider"], r["model"], r["cost_basis"], r["transport"], r["cost"], r["end_reason"]) == ("ok", "langchain", "local", "scripted", "local", "mcp", 0, "step_budget"), r
turns = c.execute("SELECT parser, model_reported, reply_text FROM model_turns WHERE run_id = ? ORDER BY n", (r["run_id"],)).fetchall()
assert turns[0] == ("langchain/1", "scripted", "I look first.") and len(turns) == r["steps"] + 1, turns
assert c.execute("SELECT count(*) FROM turn_calls WHERE run_id = ? AND tool = 'step' AND step_link = 'envelope'", (r["run_id"],)).fetchone()[0] == r["steps"]
sent = json.loads(open(sys.argv[3]).readline())["body"]
assert [m["role"] for m in sent["messages"]] == ["system", "user"] and "it will not run twice" in sent["messages"][0]["content"] and sent["messages"][1]["content"] == "Play as far as you can."
assert not any("strict" in t["function"] for t in sent["tools"])
EOF
# reflection with a player that is not Claude: each writer's own session is continued after its run and saves a note, which the reader starts with
ctl; POSTGUARD=$GUARD5 mknote lr; lcplayer; RELAY_CHILD= relay; RC=$?; snap; kill "$MODELPID"; wait "$MODELPID" 2> /dev/null
[ "$RC" = 0 ] && [ "$(sj lr state)" = complete ] || fail "langchain reflection: rc=$RC $(cat "$T/out.log")"
pyc "$T/rows.jsonl" "$GRUESIGHT_WORKSPACE/gruesight.db" <<'EOF' || fail "langchain reflection rows"
import json, sqlite3, sys
rows, c = [json.loads(l) for l in open(sys.argv[1])], sqlite3.connect(sys.argv[2])
writers = [r for r in rows if r["role"] == "writer"]
assert len(rows) == 5 and len(writers) == 2 and all(r["status"] == "ok" for r in rows), rows
assert all((r["note_ok"], r["note_failure"], r["note_model"], r["note_cost"]) == (True, "none", "scripted", 0) for r in writers) and writers[0]["notes_written"] == 1, writers
for r in rows:
    said = [t for t, in c.execute("SELECT reply_text FROM model_turns WHERE run_id = ? AND role = 'note_writer' ORDER BY n", (r["run_id"],))]
    assert said == (["I ran into it.", "Done."] if r["role"] == "writer" else []), said
EOF
echo "test_relay: case 17 ok"
else
echo "test_relay: case 17 SKIPPED: no .venv-langchain (make langchain)"
fi
fi

# 18) reflection with the built-in tool loop for real, not the stub: each writer's own session is continued after its run and saves a note, which the reader starts with
if want 18; then
printf '%s' '[{"text": "I look first.", "calls": [["look", {}]]}, {"calls": [["step", {"action": "hold right 4"}]]}, {"when": "Play is over", "text": "I ran into it.", "calls": [["save_note", {"text": "jump before the edge"}]]}, {"when": "noted", "text": "Done."}]' > "$T/model18.json"
"$PY" -I "$HERE/players/langchain/fake_model.py" "$T/model18.json" "$T/model18.log" > "$T/model18.port" & MODELPID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$T/model18.port" ] && break; sleep 0.5; done
ctl; POSTGUARD=$GUARD5 mknote tr
"$PY" -I -c 'import sys;p=sys.argv[1];t=open(p).read();open(p,"w").write(t.replace("[guards]", sys.argv[2]+"[guards]", 1))' "$ST/experiment.toml" \
  "$(printf '[player]\nconnector = "rig"\nprovider = "local"\nmodel = "scripted"\nbase_url = "http://127.0.0.1:%s/v1"\n' "$(cat "$T/model18.port")")
"
RELAY_CHILD= relay; RC=$?; snap; kill "$MODELPID"; wait "$MODELPID" 2> /dev/null
[ "$RC" = 0 ] && [ "$(sj tr state)" = complete ] || fail "rig reflection: rc=$RC $(cat "$T/out.log")"
pyc "$T/rows.jsonl" "$GRUESIGHT_WORKSPACE/gruesight.db" <<'EOF' || fail "rig reflection rows"
import json, sqlite3, sys
rows, c = [json.loads(l) for l in open(sys.argv[1])], sqlite3.connect(sys.argv[2])
writers = [r for r in rows if r["role"] == "writer"]
assert len(rows) == 5 and len(writers) == 2 and all((r["status"], r["connector"]) == ("ok", "rig") for r in rows), rows
assert all((r["note_ok"], r["note_failure"], r["note_model"], r["note_cost"]) == (True, "none", "scripted", 0) for r in writers) and writers[0]["notes_written"] == 1, writers
for r in rows:
    said = [t for t, in c.execute("SELECT reply_text FROM model_turns WHERE run_id = ? AND role = 'note_writer' ORDER BY n", (r["run_id"],))]
    assert said == (["I ran into it.", "Done."] if r["role"] == "writer" else []), said
EOF
# openai-chat with max_tokens (no usage.cost returned by the server): completes end to end and stamps cost_basis = unreported
"$PY" -I "$HERE/players/langchain/fake_model.py" "$T/model18.json" "$T/model18b.log" > "$T/model18b.port" & MODELPID2=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$T/model18b.port" ] && break; sleep 0.5; done
ctl; mkone oc
"$PY" -I -c 'import sys;p=sys.argv[1];t=open(p).read();open(p,"w").write(t.replace("[guards]", sys.argv[2]+"[guards]", 1))' "$ST/experiment.toml" \
  "$(printf '[player]\nconnector = "rig"\nprovider = "openai-chat"\nmodel = "scripted"\nbase_url = "http://127.0.0.1:%s/v1"\napi_key_env = "FAKE_COMPAT_KEY"\nmax_tokens = 50000\n' "$(cat "$T/model18b.port")")
"
RELAY_CHILD= FAKE_COMPAT_KEY=compat-secret-value relay; RC=$?; snap; kill "$MODELPID2"; wait "$MODELPID2" 2> /dev/null
[ "$RC" = 0 ] && [ "$(sj oc state)" = complete ] || fail "rig openai-chat max_tokens: rc=$RC $(cat "$T/out.log")"
pyc "$T/rows.jsonl" <<'EOF' || fail "rig openai-chat max_tokens rows"
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
assert len(rows) == 1 and (rows[0]["status"], rows[0]["connector"], rows[0]["provider"], rows[0]["cost_basis"], rows[0]["cost"]) == ("ok", "rig", "openai-chat", "unreported", 0), rows
EOF
! grep -rq compat-secret-value "$T/out.log" "$(EXPDIR oc)/relay.log" "$T/rows.jsonl" || fail "openai-chat key was logged"
# the same, but the server reports a cost for every request: it is recorded, and the dollar ceiling (0.20) stops the session at it, in both players
"$PY" -I -c 'import json,sys;s=json.load(open(sys.argv[1]));[r.update(cost=0.15) for r in s];json.dump(s,open(sys.argv[2],"w"))' "$T/model18.json" "$T/model18c.json"
for who in rig langchain; do
  [ "$who" = rig ] || [ -x "$HERE/.venv-langchain/bin/python" ] || { echo "test_relay: case 18 langchain SKIPPED: no .venv-langchain (make langchain)"; continue; }
  "$PY" -I "$HERE/players/langchain/fake_model.py" "$T/model18c.json" "$T/model18c-$who.log" > "$T/model18c-$who.port" & MODELPID3=$!
  for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$T/model18c-$who.port" ] && break; sleep 0.5; done
  ctl; mkone "oc-$who"
  "$PY" -I -c 'import sys;p=sys.argv[1];t=open(p).read();open(p,"w").write(t.replace("[guards]", sys.argv[2]+"[guards]", 1))' "$ST/experiment.toml" \
    "$(printf '[player]\nconnector = "%s"\nprovider = "openai-chat"\nmodel = "scripted"\nbase_url = "http://127.0.0.1:%s/v1"\napi_key_env = "FAKE_COMPAT_KEY"\nmax_tokens = 50000\n' "$who" "$(cat "$T/model18c-$who.port")")
"
  RELAY_CHILD= FAKE_COMPAT_KEY=compat-secret-value relay; RC=$?; snap; kill "$MODELPID3"; wait "$MODELPID3" 2> /dev/null
  [ "$RC" = 4 ] || fail "$who openai-chat over the ceiling: rc=$RC $(cat "$T/out.log")"
  pyc "$T/rows.jsonl" <<'EOF' || fail "$who openai-chat reported-cost rows: $(cat "$T/rows.jsonl")"
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
assert len(rows) == 1 and (rows[0]["cost_basis"], rows[0]["cost"]) == ("reported", 0.3), rows
EOF
done
echo "test_relay: case 18 ok"
fi

if [ -n "${ONLY:-}" ]; then
  [ "$NRAN" -gt 0 ] || { echo "test_relay: ONLY=\"$ONLY\" matched no case"; exit 1; }
  echo "test_relay: ONLY=\"$ONLY\": $NRAN case(s) ran, $NSKIP skipped; this is not a full run"
else
  echo "test_relay: ok"
fi
