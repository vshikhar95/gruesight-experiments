#!/usr/bin/env bash
# Run one isolated headless Codex player through `playtrace mcp`. It makes a fresh CODEX_HOME (this folder's config.toml
# verbatim, plus a symlink to the existing Codex login ~/.codex/auth.json, never copied or printed), a bin dir whose
# `playtrace` is the pinned binary, and runs `codex exec` from an empty folder (no AGENTS.md anywhere it looks).
# The caller exports PLAYTRACE_BIN and the binding: PLAYTRACE_ROLE, PLAYTRACE_RUN, PLAYTRACE_GAME, optionally
# PLAYTRACE_NOTEBOOK, PLAYTRACE_NOTES_MODE, PLAYTRACE_EXPERIENCE_SINCE_FORK, PLAYTRACE_MEMORY_WRITE, PLAYTRACE_NOTE_SOURCE.
# usage: run-child.sh <out-dir> <model> <prompt> [--resume <thread id> | --ask]
#   --resume continues the session of the run's player (session.py puts its file together again) with the tools PLAYTRACE_ROLE has now; --ask is a fresh question, with no MCP server and no run.
#   Both come after the run and add to <out-dir> (<run>/cycle/note or probe): codex.jsonl, and a rollout-NNN-*.jsonl with only what this call added.
#   out-dir gets resumes.txt (`codex exec resume` count), codex.jsonl (the --json event stream, all turns), last.txt (final message), rollout-*.jsonl (the session log), config.toml.
set -u
AFTER="" SID=""
case $#${4:+:$4} in 3) ;; 5:--resume) AFTER=resume SID=$5 ;; 4:--ask) AFTER=ask ;; *) echo "usage: run-child.sh <out-dir> <model> <prompt> [--resume <thread id> | --ask]" >&2; exit 2 ;; esac
# Tool names the Codex model sees (code mode ALL_TOOLS): every MCP tool is reached only through `exec`. Measured on codex 0.163
# (2026-11-28); MUST be re-measured when the Codex version changes (scripts/probe_codex_isolation.py checks this list). The role's mcp__playtrace__* tools are appended below.
CODEX_BASE_TOOLS=exec,apply_patch,clock__curr_time,list_mcp_resource_templates,list_mcp_resources,read_mcp_resource
CODEX_TOOLS_SOURCE="codex 0.163 code mode, measured 2026-11-28 (ALL_TOOLS)"
HERE=$(cd "$(dirname "$0")" && pwd); OUT=$1 MODEL=$2 PROMPT=$3
[ -n "${PLAYTRACE_BIN:-}" ] && [ -x "$PLAYTRACE_BIN" ] || { echo "run-child.sh: PLAYTRACE_BIN must name the playtrace binary" >&2; exit 2; }
[ -f "$HOME/.codex/auth.json" ] || { echo "run-child.sh: no ~/.codex/auth.json (codex login first)" >&2; exit 2; }
# The tool timeout must exceed the connector's wait, which exceeds the run's step deadline plus rebuild budget (design D7): one
# function computes it (`playtrace mcp-timeouts`, ms); Codex takes seconds.
if [ "$AFTER" = ask ]; then MS=0; else MS=$("$PLAYTRACE_BIN" mcp-timeouts "${PLAYTRACE_RUN:?run-child.sh: PLAYTRACE_RUN must name the run}") || exit 2; fi
TOOL_TIMEOUT_SEC=$(( (MS + 999) / 1000 ))
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/playtrace-codex.XXXXXX") || exit 2
CH="$TMP/home"; WD="$TMP/cwd"; BINDIR="$TMP/bin"; UH="$TMP/userhome"; mkdir -p "$CH" "$WD" "$BINDIR" "$UH"
cp "$HERE/config.toml" "$CH/config.toml"
if [ "$AFTER" = ask ]; then sed '/^\[mcp_servers\.playtrace\]$/,$d' "$HERE/config.toml" > "$CH/config.toml"; unset PLAYTRACE_RUN; fi   # its last table: without it there is no game server
if [ "$AFTER" = resume ]; then python3 -I "$HERE/session.py" restore "$PLAYTRACE_RUN" "$OUT" "$SID" "$CH" || { rm -rf "$TMP"; exit 2; }; fi
ln -s "$HOME/.codex/auth.json" "$CH/auth.json"
ln -s "$(cd "$(dirname "$PLAYTRACE_BIN")" && pwd)/$(basename "$PLAYTRACE_BIN")" "$BINDIR/playtrace"
# The surface file this run's server writes is the one that was not there before: compare names, not file times (no sleep).
[ "$AFTER" = ask ] || ls "$PLAYTRACE_RUN/cycle" 2> /dev/null | grep '^surface.*\.json$' | sort > "$TMP/seen" || true
# Codex gets the PLAYTRACE_* variables config.toml hands on to the MCP server (`env_vars`) and no other: not the binary, the model, a key's name or a wall limit.
KEYS=$(sed -n 's/^env_vars = \[\(.*\)\]$/\1/p' "$HERE/config.toml" | tr -d '" ' | tr ',' ' ')
[ -n "$KEYS" ] || { echo "run-child.sh: no one-line env_vars list in $HERE/config.toml" >&2; exit 2; }
PT_ENV=(); [ "$AFTER" = ask ] || for k in $KEYS; do [ "$k" = PLAYTRACE_RESUMED ] || [ -z "${!k+x}" ] || PT_ENV+=("$k=${!k}"); done
KILLED=
trap 'KILLED=1' TERM  # a wall-clock kill (relay-child.sh) ends codex and forbids a resume; the steps below (rollout copy, cleanup) still run
# Codex's own HOME is an empty folder (its login comes from CODEX_HOME); only the MCP server gets the real one, which a game adapter it starts may need.
CENV=(env -i HOME="$UH" PATH="$BINDIR:$PATH" USER="${USER:-}" TERM="${TERM:-xterm}" CODEX_HOME="$CH" ${PT_ENV[@]+"${PT_ENV[@]}"})   # bash 3.2 calls an empty array unset
MCP=(-c "mcp_servers.playtrace.tool_timeout_sec=$TOOL_TIMEOUT_SEC" -c "mcp_servers.playtrace.env.HOME=\"$HOME\""); [ "$AFTER" != ask ] || MCP=()
CFLAGS=(${MCP[@]+"${MCP[@]}"} --skip-git-repo-check --strict-config --ignore-rules --dangerously-bypass-hook-trust --json -m "$MODEL" -o "$OUT/last.txt")
case $AFTER in
  "") "${CENV[@]}" codex exec "${CFLAGS[@]}" -s read-only -C "$WD" "$PROMPT" < /dev/null > "$OUT/codex.jsonl" 2> "$OUT/codex.err" ;;
  ask) rm -f "$OUT/last.txt"; "${CENV[@]}" codex exec "${CFLAGS[@]}" -s read-only -C "$WD" "$PROMPT" < /dev/null >> "$OUT/codex.jsonl" 2>> "$OUT/codex.err" ;;
  resume) rm -f "$OUT/last.txt"; (cd "$WD" && exec "${CENV[@]}" PLAYTRACE_RESUMED=1 codex exec resume "${CFLAGS[@]}" "$SID" "$PROMPT") < /dev/null >> "$OUT/codex.jsonl" 2>> "$OUT/codex.err" ;;   # as in the loop below
esac
rc=$?
# Record the transport difference in surface.json (newest one the server wrote during this run).
SF=""; [ "$AFTER" = ask ] || SF=$(ls -t "$PLAYTRACE_RUN"/cycle/surface*.json 2> /dev/null | while read -r f; do grep -qxF "$(basename "$f")" "$TMP/seen" || { echo "$f"; break; }; done)
if [ -n "$SF" ]; then
  if [ "${PLAYTRACE_ROLE:-player}" = reflect ]; then RT=save_note,replace_note,list_notes; else
    RT=step,look,help; [ -n "${PLAYTRACE_NOTEBOOK:-}" ] && { RT=$RT,list_notes; [ "${PLAYTRACE_MEMORY_WRITE:-free}" != off ] && RT=$RT,save_note,replace_note; }
  fi
  NAMES=$CODEX_BASE_TOOLS; for t in ${RT//,/ }; do NAMES=$NAMES,mcp__playtrace__$t; done
  CV=$(env -i HOME="$UH" PATH="$BINDIR:$PATH" CODEX_HOME="$CH" codex --version 2> /dev/null | head -1)
  "$PLAYTRACE_BIN" surface-fill "$SF" --tool-names-seen "$NAMES" --source "$CODEX_TOOLS_SOURCE" \
    --client-json "{\"codex_version\":\"$CV\",\"model\":\"$MODEL\",\"code_mode\":true}" || echo "run-child.sh: surface-fill failed" >&2
fi
# The Stop hook of config.toml keeps the player going inside its session. If codex ended all the same, resume that session while `playtrace resume-prompt` prints a message.
# This stays AFTER surface-fill: each resume restarts the MCP server, which writes surface-N.json, and the ledger hashes only the first surface.json.
if [ -z "$AFTER" ]; then
RESUMES=0; echo 0 > "$OUT/resumes.txt"
SID=$(python3 -I -c 'import json,sys
print(next(d["thread_id"] for d in map(json.loads, open(sys.argv[1])) if d.get("type") == "thread.started"))' "$OUT/codex.jsonl" 2> /dev/null)
while [ "$rc" = 0 ] && [ -z "$KILLED" ]; do
  MSG=$("$PLAYTRACE_BIN" resume-prompt "$PLAYTRACE_RUN") || { echo "run-child.sh: resume-prompt failed, not resuming" >&2; break; }
  [ -n "$MSG" ] && [ -z "$KILLED" ] || break
  [ -n "$SID" ] || { echo "run-child.sh: no thread.started in codex.jsonl, cannot resume" >&2; break; }
  RESUMES=$((RESUMES + 1)); echo "$RESUMES" > "$OUT/resumes.txt"
  # `exec resume` takes no -C or -s: the folder is the cwd, the sandbox comes from config.toml.
  # PLAYTRACE_RESUMED (in config.toml env_vars): the new MCP server must not call the last result unseen, this thread has read it.
  (cd "$WD" && exec "${CENV[@]}" PLAYTRACE_RESUMED=1 codex exec resume "${CFLAGS[@]}" "$SID" "$MSG") < /dev/null >> "$OUT/codex.jsonl" 2>> "$OUT/codex.err"
  rc=$?
done
find "$CH/sessions" -name 'rollout-*.jsonl' -exec cp {} "$OUT/" \; 2> /dev/null
else python3 -I "$HERE/session.py" keep "$OUT" "$CH" || rc=1; fi
cp "$CH/config.toml" "$OUT/config.toml"
echo "mcp_servers.playtrace.tool_timeout_sec=$TOOL_TIMEOUT_SEC" > "$OUT/config-override.txt"
rm -rf "$TMP"
exit $rc
