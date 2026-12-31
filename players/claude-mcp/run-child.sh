#!/usr/bin/env bash
# Run one isolated Claude player that plays through `playtrace mcp` (no Bash). Everything static lives in this folder
# (.mcp.json, .claude/); the caller exports PLAYTRACE_BIN, PLAYTRACE_ROLE, PLAYTRACE_RUN, PLAYTRACE_GAME (and optionally
# PLAYTRACE_NOTEBOOK, PLAYTRACE_NOTES_MODE, ...), which the MCP server inherits. The server decides which of the five tools exist.
# The model is always passed explicitly (`--model`) from PLAYTRACE_MODEL, which the caller sets from the manifest's guards.model (a player and a `resume`) or from the
# declaration's model for the call (an `ask`); the agent file names no model, and a launch without one is refused before claude runs.
# usage: run-child.sh <max-turns> <prompt> [extra claude flags...]     (e.g. --resume <id>: same folder, same flags)
set -u
[ $# -ge 2 ] || { echo "usage: run-child.sh <max-turns> <prompt> [extra claude flags...]" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); TURNS=$1 PROMPT=$2; shift 2
[ -n "${PLAYTRACE_MODEL:-}" ] || { echo "run-child.sh: PLAYTRACE_MODEL is not set: the model is pinned by the caller (the manifest's guards.model), never by this folder" >&2; exit 2; }
# (checked before the temp copy below, so a refusal costs nothing and needs no tools on PATH; a writer call has no MCP server, so no timeout)
if [ "${RUN_MODE:-}" != writer ]; then
  # MCP_TOOL_TIMEOUT (ms) must be above the connector's wait, which is above the run's step deadline plus rebuild budget (design D7).
  # One function computes it (`playtrace mcp-timeouts`). A value from the environment is used only if it is not below that.
  NEED=
  if [ -n "${PLAYTRACE_BIN:-}" ] && [ -n "${PLAYTRACE_RUN:-}" ]; then NEED=$("$PLAYTRACE_BIN" mcp-timeouts "$PLAYTRACE_RUN") || exit 2; fi
  if [ -z "${MCP_TOOL_TIMEOUT:-}" ]; then
    [ -n "$NEED" ] || { echo "run-child.sh: set MCP_TOOL_TIMEOUT, or PLAYTRACE_BIN and PLAYTRACE_RUN so it can be computed" >&2; exit 2; }
    MCP_TOOL_TIMEOUT=$NEED
  elif [ -n "$NEED" ] && [ "$MCP_TOOL_TIMEOUT" -lt "$NEED" ] 2> /dev/null; then
    echo "run-child.sh: MCP_TOOL_TIMEOUT=$MCP_TOOL_TIMEOUT ms is below the $NEED ms this run needs (step deadline + rebuild budget + margins); unset it or raise it" >&2; exit 2
  fi
fi
# The model is launched from a temp COPY of this folder, outside any repo, so no CLAUDE.md of the operator's repo or its parent folders can reach it (design doc 12).
# The base is ${TMPDIR:-/tmp} (the relay's env -i has no TMPDIR); it and all its parents must hold no CLAUDE.md and no .git (an empty .git directory, as some cloud sandboxes mount, does not count), or the launch is refused.
# A player and its later `--resume` must run from the SAME path (Claude stores a session per working directory), so the player's folder is named from a hash of
# PLAYTRACE_RUN, which both calls carry; it is removed and copied fresh (dotfiles included) on every launch. A writer call never resumes: a fresh mktemp folder, left behind (small).
BASE=$(cd "${TMPDIR:-/tmp}" && pwd -P) || exit 2
# Only a real .git directory that is listed and found empty is not a repository; one that cannot be listed counts.
git_marker() {
  [ -e "$1/.git" ] || [ -L "$1/.git" ] || return 1
  [ -d "$1/.git" ] && [ ! -L "$1/.git" ] || return 0
  local inside; inside=$(ls -A "$1/.git" 2> /dev/null) && [ -z "$inside" ] && return 1
  return 0
}
d=$BASE
while :; do
  if [ -e "$d/CLAUDE.md" ] || [ -e "$d/CLAUDE.local.md" ] || [ -e "$d/.claude/CLAUDE.md" ] || git_marker "$d"; then
    echo "run-child.sh: $d holds a CLAUDE.md or is inside a git work tree: set TMPDIR to a folder outside any repo" >&2; exit 2
  fi
  [ "$d" = / ] && break; d=${d%/*}; d=${d:-/}   # parameter expansion, not dirname: the loop must end even with no usable PATH
done
# Everything lives under a per-user private folder (mode 700, not a symlink, ours), never directly in shared /tmp: nobody else can pre-create or symlink the paths below.
ME=$(id -u); PRIV=$BASE/playtrace-$ME
mkdir -m 700 "$PRIV" 2> /dev/null
OWNER=$(stat -c %u "$PRIV" 2> /dev/null || stat -f %u "$PRIV" 2> /dev/null)   # GNU first: GNU `stat -f` prints to stdout before failing
{ [ -d "$PRIV" ] && [ ! -L "$PRIV" ] && [ "$OWNER" = "$ME" ]; } || { echo "run-child.sh: $PRIV is not a real directory owned by uid $ME: refusing" >&2; exit 2; }
chmod 700 "$PRIV" || exit 2
if [ "${RUN_MODE:-}" != writer ] && [ -n "${PLAYTRACE_RUN:-}" ]; then
  CWD=$PRIV/player-$(printf %s "$PLAYTRACE_RUN" | shasum -a 256 | cut -c1-16); rm -rf "$CWD"; mkdir -m 700 "$CWD" || exit 2
else
  CWD=$(mktemp -d "$PRIV/writer.XXXXXX") || exit 2
fi
cp -R "$HERE/." "$CWD/" && cd "$CWD" || exit 2
# RUN_MODE=writer: a fresh call that has NO tools (a note method's `ask`): no MCP config, an empty tool list, no allowed tools, and nothing that names a run, role,
# notebook, game or note source in its environment. A writer that needs notes gets their text in its prompt; the harness writes the notes.
if [ "${RUN_MODE:-}" = writer ]; then
  exec env -u CLAUDE_CODE_SESSION_ID -u PLAYTRACE_BIN -u PLAYTRACE_ROLE -u PLAYTRACE_RUN -u PLAYTRACE_GAME -u PLAYTRACE_NOTEBOOK -u PLAYTRACE_NOTE_SOURCE \
    -u PLAYTRACE_WORKSPACE -u PLAYTRACE_MEMORY_WRITE -u PLAYTRACE_NOTES_MODE -u PLAYTRACE_EXPERIENCE_SINCE_FORK CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 \
    claude -p "$PROMPT" --model "$PLAYTRACE_MODEL" --max-turns "$TURNS" --setting-sources project,local --strict-mcp-config --tools "" "$@"
fi
# The tools of this role: a player has step, look and help; list_notes only when the connector gets a notebook, and save_note and replace_note only when notes may be written;
# the reflect role has only the note tools. The connector lists the same set (it decides from the same variables), so a client flag and the server agree.
P=mcp__playtrace__
if [ "${PLAYTRACE_ROLE:-player}" = reflect ]; then TOOLS=${P}list_notes; [ "${PLAYTRACE_MEMORY_WRITE:-free}" = off ] || TOOLS=$TOOLS,${P}save_note,${P}replace_note
else
  TOOLS=${P}step,${P}look,${P}help
  if [ -n "${PLAYTRACE_NOTEBOOK:-}" ]; then TOOLS=$TOOLS,${P}list_notes; [ "${PLAYTRACE_MEMORY_WRITE:-free}" = off ] || TOOLS=$TOOLS,${P}save_note,${P}replace_note; fi
fi
ALLOWED=(); for t in ${TOOLS//,/ }; do ALLOWED+=("$t"); done
# What this launch tells the player, kept with the run: the prompt, our player text and the flags. (The tools and the server's instructions are in cycle/surface.json.)
# requests.jsonl has every request as the model got it, with what Claude Code adds of its own; keep_requests.py makes it from the files Claude Code writes, and takes the
# account out. It follows this process, which becomes claude, so the files are cleaned up even when claude is killed. Without python3 no request is kept.
KEEP=()
if [ -n "${PLAYTRACE_RUN:-}" ]; then
  N=1; mkdir -p "$PLAYTRACE_RUN/cycle/claude" || exit 2
  while ! mkdir "$PLAYTRACE_RUN/cycle/claude/launch-$N" 2> /dev/null; do N=$((N + 1)); [ "$N" -le 10000 ] || { echo "run-child.sh: cannot keep the prompt in $PLAYTRACE_RUN/cycle/claude" >&2; exit 2; }; done
  SAID=$PLAYTRACE_RUN/cycle/claude/launch-$N
  { printf %s "$PROMPT" > "$SAID/prompt.txt" && cp "$CWD/.claude/agents/player.md" "$SAID/player.md" \
    && printf '%s\n' --model "$PLAYTRACE_MODEL" --max-turns "$TURNS" --tools "$TOOLS" "$@" > "$SAID/flags.txt"; } || { echo "run-child.sh: cannot keep the prompt in $SAID" >&2; exit 2; }
  if command -v python3 > /dev/null; then
    mkdir -m 700 "$SAID/raw" || exit 2
    KEEP=(OTEL_LOG_RAW_API_BODIES="file:$SAID/raw" PLAYTRACE_REQUESTS="$SAID")
    python3 "$HERE/keep_requests.py" watch "$SAID" $$ < /dev/null > /dev/null 2>&1 &
  fi
fi
# The Stop hook of .claude/settings.json asks playtrace when the player wants to stop: it is told to go on until the run is over, and playtrace itself gives up after
# `[store] max_resumes` reminders in a row, so claude's own cap on them (8) is lifted out of the way.
exec env -u CLAUDE_CODE_SESSION_ID -u OTEL_LOG_RAW_API_BODIES ${KEEP[@]+"${KEEP[@]}"} CLAUDE_CODE_STOP_HOOK_BLOCK_CAP=100000 CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 MCP_TOOL_TIMEOUT="$MCP_TOOL_TIMEOUT" \
  claude -p "$PROMPT" --agent player --model "$PLAYTRACE_MODEL" --max-turns "$TURNS" \
  --setting-sources project,local --strict-mcp-config --mcp-config "$CWD/.mcp.json" \
  --tools "$TOOLS" --allowedTools "${ALLOWED[@]}" "$@"
