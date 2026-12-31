# Isolated Codex player through `playtrace mcp`

`config.toml` is complete and static (copied verbatim into a fresh `CODEX_HOME` per launch; `-m` overrides its placeholder model).
It starts `playtrace mcp` from PATH and passes only the listed `PLAYTRACE_*` variables through (`env_vars`).

    PLAYTRACE_BIN=... PLAYTRACE_ROLE=player PLAYTRACE_RUN=... PLAYTRACE_GAME=... ./run-child.sh <out-dir> <model> "Play."

`run-child.sh` links `~/.codex/auth.json` (never copied or printed), puts a `playtrace` symlink to `$PLAYTRACE_BIN` first on PATH,
and runs `codex exec` under `env -i` from an empty directory. The out-dir gets `codex.jsonl`, `last.txt`, the rollout log and the
config used. A Stop hook in `config.toml` asks `playtrace resume-prompt` when the player wants to end, so it goes on in the same session until the run is over (`--dangerously-bypass-hook-trust`
lets that one hook run in the fresh home, which has no other). If codex ended all the same, the launcher resumes the session (`codex exec resume <thread id>`) while `playtrace resume-prompt` says to, and writes the count to `resumes.txt`. A resumed exec sets `PLAYTRACE_RESUMED=1`, so its new MCP server does not call the run's last result unseen.

## As a relay launcher: `relay-child.sh`

`relay-child.sh <max-turns> <prompt> --output-format json` is the relay's contract. It runs `run-child.sh $PLAYTRACE_RUN/cycle/codex $PLAYTRACE_MODEL <prompt>`
under the wall-clock limit `PLAYTRACE_WALL_SECS` (required; Codex has no turn or cost cap, and `<max-turns>` is ignored). At the limit it sends SIGTERM to the
whole process group (run-child.sh still copies the rollout and cleans up), then SIGKILL after 20 s. It always prints one Claude-shaped result JSON:

    {"type":"result","subtype":"success","total_cost_usd":0,"cost_basis":"subscription","num_turns":1,"stop_reason":"completed","is_error":false,
     "modelUsage":{"gpt-6-luna":{"inputTokens":8162,"outputTokens":5}}}

- `subtype`: `error_max_turns` when the wall limit fired (`stop_reason: wall_time`), `error_during_execution` when codex exited non-zero, else `success`.
- Cost is 0 under the ChatGPT login (`cost_basis: subscription`: not money).
- `modelUsage` key: the last `turn_context` line of the copied `rollout-*.jsonl`, `payload.model` (what Codex ran the turn with; the `codex.jsonl` stream names no model). Omitted when unreadable.
- Tokens: the usage of the last `turn.completed` event of `codex.jsonl`, which is cumulative over the thread, resumes included (`usage.input_tokens` includes the cached part, `usage.output_tokens`).
- Real codex 0.163 samples (trimmed, redacted) are in `fixtures/`. Tests: `uv run pytest players/codex`.


## After the run

A note method or a probe asks for one of two calls (`scripts/stage_c/note_method.py`). Both need `PLAYTRACE_RECORD` (`<run>/cycle/note` or `<run>/cycle/probe`), run under
`PLAYTRACE_WALL_SECS`, and exit 1 when the call failed.

- `relay-child.sh <max-turns> <prompt> --resume <thread id>` continues the player's own session with the tools of the role it now has (`PLAYTRACE_ROLE=reflect`: the notes). Each launch has
  a fresh `CODEX_HOME`, so `session.py` puts the session's file together again from the rollouts the run kept.
- `RUN_MODE=writer relay-child.sh ...` is a fresh question, with no game server. Codex cannot be started without its built-in tools (`apply_patch`, `clock__curr_time`, the MCP resource
  tools), so it is not strictly free of tools: the sandbox is read-only and the folder empty, and the trace check rejects a run in which it called one other than the clock.

The record holds `codex.jsonl` (all calls) and one `rollout-NNN-*.jsonl` per call with only what that call added, so no reader counts the play's calls again.
