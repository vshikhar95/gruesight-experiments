#!/usr/bin/env bash
# Run one isolated Claude player (the `player` agent of this folder). The caller sets the environment (env -i plus OTel vars);
# this adds the isolation flags. env PLAYER_AGENT picks the agent file (player = haiku, player-sonnet = sonnet); the model
# comes only from that file (no --model).
# usage: run-child.sh <playtrace> <max-turns> <prompt> [extra claude flags, e.g. --output-format json --resume ID]
# One launcher for every turn (play, reflect, recognition): the same flags on each launch, so a resume gets the same tools
# (resume spike, 2026-11-28: rules given as flags on the first launch only were lost on resume). The allow rule is passed as a
# flag on EVERY launch, because a project .claude/settings.json allow rule applies in `claude -p` only when the repo root is
# trusted in ~/.claude.json (code.claude.com/docs permissions), and trusting it is the owner's call; settings.json keeps the
# same rule and the denies as documentation and for trusted use. This script adds the isolation flags.
# env RUN_MODE=writer (the lmgame-reflect writer call, spec 4.5): the same isolation flags, but `--agent writer` (no play system prompt),
# `--tools ""` and no allow rule; the caller passes --max-turns 1 and no --resume.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); PT=$1 TURNS=$2 PROMPT=$3; shift 3
cd "$HERE" || exit 2
AGENT=${PLAYER_AGENT:-player} TOOLS=(--tools Bash --allowedTools "Bash($PT:*)")
[ "${RUN_MODE:-}" = writer ] && { AGENT=writer; TOOLS=(--tools ""); }
exec env -u CLAUDE_CODE_SESSION_ID CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 \
  claude -p "$PROMPT" --agent "$AGENT" --max-turns "$TURNS" \
  --setting-sources project,local --strict-mcp-config --mcp-config "$HERE/empty-mcp.json" \
  "${TOOLS[@]}" "$@"
