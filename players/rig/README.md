# Built-in Rig player (`gruesight play`) as a relay launcher

`run-child.sh <max-turns> <prompt> --output-format json` runs `gruesight play` (built on `rig-core`) from an empty folder under `${TMPDIR:-/tmp}/gruesight-<uid>/` (mode 700)
and prints ONE Claude-shaped result JSON on stdout, even when play fails (it always exits 0 once play has started; the outcome is in `subtype`).
play's own stdout and stderr go to `$GRUESIGHT_RUN/cycle/play.out` and `play.err`.

Env: `GRUESIGHT_BIN`, `GRUESIGHT_RUN`, `GRUESIGHT_MODEL`, `GRUESIGHT_PROVIDER` (`openrouter`, `nvidia`, `openai-chat`, or `local`), `GRUESIGHT_MAX_COST_USD` (all required; omitted from `gruesight play` args for `nvidia`, which is a trial endpoint without reported cost);
`GRUESIGHT_BASE_URL` (optional), `GRUESIGHT_API_KEY_ENV` (optional uppercase env var name), `GRUESIGHT_MAX_TOKENS` (optional), `GRUESIGHT_ALLOW_PAID=1` (adds `--allow-paid`), `GRUESIGHT_KEY_ENV=<UPPERCASE_VAR>` + `GRUESIGHT_KEY_FD=<fd>` (the relay hands the key's value on that inherited fd, never in an argv; the launcher exports it for play and never prints it; an already-exported key still works for direct use);
and the binding play reads itself (`GRUESIGHT_GAME`, `ROLE`, `NOTEBOOK`, `MEMORY_WRITE`, ... as in `BindArgs`; paths absolute).

`--max-acts` is the run's `step_budget` plus one (read from `$GRUESIGHT_RUN/config.toml`, a number play cannot reach when the copy has none), so the
harness closes the run at its budget and play stops on the closed step (`stop_reason: run_closed`), not on its own cap.

Result, from the LAST segment that this launch added to `$GRUESIGHT_RUN/play/config.json`:

    {"type":"result","subtype":"success","total_cost_usd":0.01,"modelUsage":{"<reported model>":{"inputTokens":100,"outputTokens":20}},
     "num_turns":7,"stop_reason":"model_done","is_error":false}

- `subtype`: `error_max_turns` when `stop_reason` is `max_turns`; `error_during_execution` when it starts with `error` or play exited non-zero; else `success`.
- `total_cost_usd`: `openrouter` / `openai-chat` gives play's `totals.cost_usd`, or `null` when `cost_unknown_requests` is above 0; `local` and `nvidia` (trial) give 0. `openai-chat` with `GRUESIGHT_MAX_TOKENS` passes `--allow-unknown-cost`: `total_cost_usd` is then what was reported, still capped by `GRUESIGHT_MAX_COST_USD`, and `cost_reported` says whether every request reported one.
- `modelUsage` key: `model_reported`, else `model_used`, never `model_requested`; omitted when neither is present.
- `session_id`: `tool-loop-<run id>`, what `--resume` takes.
- No new segment (play died before writing): `subtype: error_during_execution`, `total_cost_usd: null`, no `modelUsage`.

## After the run

A note method or a probe asks for one of two calls (`scripts/stage_c/note_method.py`). Both need `GRUESIGHT_RECORD`, the folder `<run>/cycle/note` or `<run>/cycle/probe`, and get
the same files there as a play gets in `<run>/play`. Both exit 1 when the call failed.

- `--resume <session id>` (`gruesight play --resume`) sends one more message in the player's own session, with the tools of the role it now has (`GRUESIGHT_ROLE=reflect`: the notes).
  The session is read back from the transcripts, so it needs a provider of the OpenAI Chat format: the others want back what they
  signed, and that is never kept. `total_cost_usd` is the session's total so far, as Claude Code's is.
- `RUN_MODE=writer` (`gruesight play --ask`) is a fresh question: only the prompt, no tools, nothing of the run. The answer is `result`.

Test (fake `gruesight`): `uv run pytest players/rig`.
