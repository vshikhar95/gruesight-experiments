# Claude player through `gruesight mcp`

A static profile: nothing here changes per launch. The caller exports `GRUESIGHT_BIN` (the pinned binary), `GRUESIGHT_ROLE`
(`player` or `reflect`), `GRUESIGHT_MODEL` (required: the model, passed to claude as `--model`; the relay sets it from the manifest's `guards.model`, a note method's `ask` call from its declaration), `GRUESIGHT_RUN`, `GRUESIGHT_GAME` and optionally `GRUESIGHT_NOTEBOOK`, `GRUESIGHT_NOTES_MODE`,
`GRUESIGHT_EXPERIENCE_SINCE_FORK`, `GRUESIGHT_MEMORY_WRITE`, and the harness-set `GRUESIGHT_NOTE_SOURCE` (stamps notes written through the note tools); `.mcp.json` starts `gruesight mcp`, which reads them (flags would win).

    GRUESIGHT_BIN=... GRUESIGHT_ROLE=player GRUESIGHT_RUN=... GRUESIGHT_GAME=... ./run-child.sh 25 "Play."
    ... ./run-child.sh 25 "Continue." --resume <session-id>     # same folder, same flags

The allowed tools are always `step`, `look`, `help`, `save_note`, `replace_note`, `list_notes`; the server lists only the ones the role and notebook allow (`reflect` gets
only the three note tools). Isolation as in `../claude`: project/local settings only, strict MCP config, advisor tool off.

Every launch keeps what it told the player in the run: `cycle/claude/launch-N/` has `prompt.txt`, `player.md` (the player text of this folder) and `flags.txt`. Tool descriptions and the
server's instructions are in `cycle/surface.json`.
`requests.jsonl` in the same folder has every request exactly as the model got it, with the text that Claude Code adds itself (its environment section, the model's name, the date and
the tokens left), and every reply. Each line keeps only what is new since an earlier one; `keep_requests.rebuild(path)` gives the whole requests back. The account's and the device's
ids are left out, the account's email is replaced, and login tokens are never in it. It needs `python3`; without it the requests are not kept.

A Stop hook in `.claude/settings.json` (the only hook) asks `gruesight resume-prompt` when the player wants to end, so it goes on in the same session until the run is over.
`scripts/check_player_cli.py claude` tests that with the installed Claude Code and a scripted model. Do not add `--bare`: it turns hooks off.

The client's tool timeout (`MCP_TOOL_TIMEOUT`) must exceed the connector's wait, which exceeds the run's step deadline plus its rebuild budget.
`run-child.sh` takes `MCP_TOOL_TIMEOUT` from its environment, or asks the binary (`gruesight mcp-timeouts $GRUESIGHT_RUN`) when it is unset.

`run-child.sh` `exec`s claude, so it cannot post-process. A launcher that runs claude with `--output-format stream-json` should
fill `tool_names_seen` from the `init` line's `tools` with `gruesight surface-fill <run>/cycle/surface.json --tool-names-seen a,b,c
--source "claude stream-json init"` and fail the session when that list differs from the role's list (`mcp__gruesight__step`, ...).

`run-child.sh` gives each role its tools: a player has `step`, `look` and `help` (and `list_notes` when the connector gets a notebook, `save_note` and `replace_note` too unless
`GRUESIGHT_MEMORY_WRITE=off`); the reflect role has only the three note tools. Under `RUN_MODE=writer` (a note method's fresh `ask` call) it starts the model with
no MCP config, an empty tool list and no `GRUESIGHT_*` variable: capabilities are per kind of call (a `resume` gets the player's environment, an `ask` gets none).

Isolation from the operator's repo: `run-child.sh` copies this folder (dotfiles included) to `${TMPDIR:-/tmp}/gruesight-<uid>/player-<hash of GRUESIGHT_RUN>` (fresh on every launch; the same path for a `--resume`, which Claude needs because it stores sessions per working directory) and runs claude from there, so no operator instructions file or auto-memory of the repo reaches the player. A writer call uses a fresh `writer.XXXXXX` folder. `scripts/canary_player_isolation.sh` checks it with one Haiku call.
