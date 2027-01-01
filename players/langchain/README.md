# LangChain player

A model from any OpenAI-compatible provider plays on [LangChain](https://docs.langchain.com/oss/python/langchain/agents)'s agent loop. Its only tools are those of `gruesight mcp`, the server the Claude and Codex players use.
LangChain owns the loop, the wire format and the retries. `play.py` adds what an experiment needs: the limits, the order of the calls and the record.

Set up once, and again after `uv.lock` changes: `make langchain` (it builds `.venv-langchain` in the repository, apart from the main environment). Test: `make test-langchain`.

In a manifest:

```toml
[player]
connector = "langchain"
provider = "nvidia"          # NVIDIA_API_KEY; or "openrouter" (OPENROUTER_API_KEY), "openai-chat" (OPENAI_API_KEY, or custom base_url + api_key_env for DeepSeek/Groq/LiteLLM), or "local" (Ollama; base_url names another server)
model = "nvidia/nemotron-3.5-lightning-30b-a3b"
```

By hand, on a run made with `gruesight new` or `fork`, `run-child.sh <max-turns> <prompt>` takes `GRUESIGHT_BIN`, `GRUESIGHT_RUN`, `GRUESIGHT_GAME`, `GRUESIGHT_ROLE=player`, `GRUESIGHT_MODEL`, `GRUESIGHT_PROVIDER`, `GRUESIGHT_MAX_COST_USD`, and optionally `GRUESIGHT_BASE_URL`, `GRUESIGHT_API_KEY_ENV`, `GRUESIGHT_MAX_TOKENS`, `GRUESIGHT_ALLOW_PAID=1`, `GRUESIGHT_NOTEBOOK` and `GRUESIGHT_MEMORY_WRITE`. It prints one result JSON in the shape the relay reads.

After a run, a note method or probe can call the same launcher in two ways, and both record into the folder `GRUESIGHT_RECORD`:

- `--resume <session id>` continues the player's session: the conversation is rebuilt from `play/transcript.jsonl`, with the tools the role allows. The model's reasoning is not part of it.
- `RUN_MODE=writer` asks a fresh question, with no run and no tools.

A player's own launch always exits 0 and reports a failure in the JSON; these two exit 1 when the call failed.

## What the model is sent

The system prompt of `gruesight prompt --transport mcp`, then the server's own instructions (other MCP clients show these to the model; LangChain leaves them out), then the user prompt and the server's tools with their schemas unchanged. LangChain adds no text, and strict mode is not used. `test_langchain_player.py` checks this on the request itself.

## What it does

- One tool call at a time, in the order the model gave them. LangGraph alone would start all calls of a reply together.
- A call whose arguments are not JSON is answered with an error. LangChain alone would end the session there.
- The session ends when the run closes, at `<max-turns>` model requests, above the cost limit, after 5 tool errors in a row, or when the model stops calling tools. While the run is not over it is then asked to go on, as `gruesight resume-prompt` says (`continue_until_budget = false` turns that off).
- `history_steps = N` sends only the last N rounds. `why` and `told_placement` are not supported, and a manifest that sets them is refused.
- A busy provider (408, 409, 429, 5xx, a lost connection, an error inside a reply) is tried again up to 9 times, waiting 2 seconds at first and at most 2 minutes. Tool calls are never retried.
- The model reported is the one the provider names in its replies. If it names none, the relay stops with `unknown_model`.
- Cost: provider-reported JSON body `usage.cost` for `openrouter` and `openai-chat` (stopping with `cost_unknown` when missing under a cap), and 0 for `local` and NVIDIA's rate-limited trial service. `--max-tokens` caps tokens per invocation on every provider (stopping with `tokens_unknown` if usage is omitted). For `openai-chat` with a token cap a reply may omit its cost: `total_cost_usd` is then what was reported, still capped in dollars, and `cost_reported` says whether every request reported one.
- LangSmith, LangChain's tracing service, is switched off.

## Files

In the run: `play/log.jsonl` and `play/transcript.jsonl` in the format of the built-in tool loop (each log line has `"writer": "langchain/1"`), `play/config.json` (limits, totals, package versions), `play/prompt.json`, and `cycle/play.err`. The reasoning a provider returns goes into `log.jsonl` (`reasoning`, null when it returned none), never into the transcript or a request.
