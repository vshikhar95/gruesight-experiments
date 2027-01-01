# Isolated Claude player profile

The Claude player for stage C style cycles, cut off from the owner's own Claude setup. `run-child.sh` runs `claude -p` from this
folder with:

- `--agent player`: `.claude/agents/player.md` is the system prompt (the game-agnostic rules); the per-cycle prompt only names the
  binary, the run and the act budget. Model haiku, Bash only.
- `--setting-sources project,local`: the user settings layer (user hooks, `advisorModel`, plugins) is not loaded; only this
  folder's `.claude/settings.json` (deny everything but Bash, `dontAsk`, no hooks).
- `--strict-mcp-config --mcp-config empty-mcp.json`: no MCP servers (claude.ai connectors included).
- `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1`: the server-side advisor tool is off. `--disallowedTools advisor` does not do this
  (2026-11-27: a child with that flag still called it).
- `--allowedTools "Bash(<gruesight>:*)"`: the binary path changes per cycle (a notebook wrapper), so it is passed here, not stored.

The Stage C cycle scripts used it (removed 2026-12-29); the relay refuses it as a launcher. A cycle is still marked `INVALID_model` if
`claude.json` shows any model besides haiku. Comparability: in profile mode the generic rules move from the user prompt into the
agent's system prompt and Claude Code's default system prompt is replaced, so profile cycles are a new condition, not a rerun of
the old ones.
