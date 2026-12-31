#!/usr/bin/env bash
# The quickstart experiment: does a player do better with notes from an earlier run? Three short runs on the mock game, through the real pipeline
# (checkpoint, manifest, gate, relay, notebook, ledger, seal). The default player is a script: no model, no key, no cost.
# usage: experiments/quickstart/quickstart.sh [--out DIR] [--player scripted | local:MODEL | openrouter:MODEL | nvidia:MODEL]
#   --out DIR   where everything goes (default: a new folder under ${TMPDIR:-/tmp}); it must not exist yet
#   --player    scripted (default); local:MODEL plays a tool-capable Ollama model; openrouter:MODEL plays a `:free` model with OPENROUTER_API_KEY; nvidia:MODEL plays NVIDIA NIM with NVIDIA_API_KEY
# Needs: cargo build --release, make venv, git. The manifest it writes is explained in docs/experiment-howto.md.
set -euo pipefail
HERE=$(cd "$(dirname "$0")/../.." && pwd); OUT="" PLAYER=scripted
usage() { sed -n '2,7p' "$0" >&2; exit 2; }
die() { echo "quickstart: $*" >&2; exit 1; }
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || usage
  case $1 in --out) OUT=$2;; --player) PLAYER=$2;; *) usage;; esac; shift 2
done
MODEL=${PLAYER#*:}
case $PLAYER in
  scripted) TABLE="";;
  local:?* | openrouter:?* | nvidia:?*) TABLE=$(printf '[player]\nconnector = "rig"\nprovider = "%s"\nmodel = "%s"' "${PLAYER%%:*}" "$MODEL");;
  *) usage;;
esac
BIN=${PLAYTRACE_BIN:-${RELAY_SRC_BIN:-$(command -v playtrace 2>/dev/null || echo "$HERE/../playtrace/target/release/playtrace")}}
[ -x "$BIN" ] || die "no playtrace binary at $BIN: install playtrace or set PLAYTRACE_BIN"
export PLAYTRACE_BIN="$BIN" RELAY_SRC_BIN="$BIN"
export PY=${PY:-$HERE/.venv/bin/python}; [ -x "$PY" ] || die "no $PY: run make venv"
if [ -n "$OUT" ]; then [ ! -e "$OUT" ] || die "$OUT exists: pick a new folder"; mkdir -p "$OUT"; else OUT=$(mktemp -d "${TMPDIR:-/tmp}/playtrace-quickstart.XXXXXX"); fi
OUT=$(cd "$OUT" && pwd -P); GAME=$OUT/game STUDY=$OUT/study
export PLAYTRACE_WORKSPACE=$OUT/workspace
mkdir -p "$GAME" "$STUDY/arms" "$PLAYTRACE_WORKSPACE"
exp() { "$PY" -I "$HERE/scripts/stage_c/experiment.py" "$@"; }

echo "== 1. The game, and a checkpoint: a finished run that every planned run starts from"
printf 'adapter = ["python3", "%s", "--flights"]\nhash_interval = 30\n' "$HERE/tests/mock_adapter.py" > "$GAME/playtrace.toml"
"$BIN" workspace init > /dev/null
exp init
CK=$(env -u CLAUDE_CODE_SESSION_ID "$BIN" new "$GAME" --start level1 --seed 0 | sed -n '1s/^run //p')
"$BIN" act "$CK" hold right 20 > /dev/null
"$BIN" close "$CK" --reason closed_by_harness --game "$GAME" > /dev/null
echo "checkpoint: $CK, tick 20"

echo "== 2. The manifest: one run without notes, one that writes notes, one that reads them"
printf 'preset = "read"\n' > "$STUDY/arms/reader.toml"
printf 'preset = "learn-free"\n' > "$STUDY/arms/writer.toml"
cat > "$STUDY/experiment.toml" <<TOML
name = "quickstart"
game = "../game"
binary_pin = "$("$PY" -I "$HERE/scripts/stage_c/relay_lib.py" sha "$BIN" | cut -c1-16)"
cap_usd = 1
seed_order = 1
step_budget = 6
exploratory = true
$TABLE
[guards]
session_ceiling_usd = 0.10
model = "$MODEL"
[[checkpoint]]
id = "start"
run = "../game/runs/$(basename "$CK")"
tick = 20
[[arm]]
id = "none"
config = "arms/reader.toml"
readers = 1
[[arm]]
id = "notes"
config = "arms/reader.toml"
readers = 1
chains = 1
writers_per_chain = 1
writer_config = "arms/writer.toml"
TOML
git -C "$STUDY" init -q   # the ledger records the manifest's commit, so the manifest lives in a git repository
git -C "$STUDY" add experiment.toml arms
git -C "$STUDY" -c core.hooksPath=/dev/null -c user.name=quickstart -c user.email=quickstart@localhost -c commit.gpgsign=false commit -qm "quickstart manifest"
echo "manifest: $STUDY/experiment.toml"
exp plan "$STUDY/experiment.toml"

echo "== 3. The relay plays the plan ($PLAYER), checks every run by replay, writes the ledger and seals it"
export RELAY_NO_OTEL=1
if [ "$PLAYER" = scripted ]; then   # the relay test's stub player: it speaks MCP to the game like a real player, with fixed moves
  printf 'COST=0\nPNOTES=2\n' > "$OUT/player.conf"
  sed "s#@CTL@#$OUT/player.conf#; s#@T@#$OUT#; s#@HERE@#$HERE#" "$HERE/scripts/stage_c/stub_child.sh" > "$OUT/player.sh"; chmod +x "$OUT/player.sh"
  export RELAY_CHILD=$OUT/player.sh
fi
"$HERE/scripts/stage_c/relay.sh" --experiment "$STUDY/experiment.toml"

echo "== 4. The result"
EXP=$PLAYTRACE_WORKSPACE/experiments/game/quickstart
"$PY" -I "$HERE/scripts/stage_c/relay_lib.py" rows "$STUDY/experiment.toml" > "$OUT/rows.jsonl"
"$PY" -I - "$OUT/rows.jsonl" "$EXP/status.json" <<'PY'
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1])]
print(f"{'run':>3}  {'arm':6} {'role':7} {'status':8} {'steps':>5} {'ticks':>5} {'deaths':>6} {'notes read':>10}")
for r in rows:
    print(f"{r['idx']:>3}  {r['arm']:6} {r['role']:7} {r['status']:8} {r['steps']:>5} {r['ticks']:>5} {r['deaths']:>6} {r['nb_read']['entries']:>10}")
print("experiment:", json.load(open(sys.argv[2]))["state"])
PY
"$PY" -I "$HERE/scripts/study_report.py" "$EXP" --out "$OUT/view"
cat <<TXT
Everything is in $OUT. One run per arm shows how the parts fit; it says nothing about whether notes help.
Next: docs/experiment-howto.md, or a real model here with --player local:MODEL.
TXT
