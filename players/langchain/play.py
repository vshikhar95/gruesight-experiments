"""One game played by a model on LangChain's agent loop (`create_agent`), with the tools of `gruesight mcp` and nothing else. Started by run-child.sh; see README.md.

LangChain owns the loop, the provider's wire format and the retries. This file adds only what an experiment needs around it (`Referee`): the limits, one tool call at a time,
and the record. The record is the built-in tool loop's own (`<run>/play/log.jsonl`, `transcript.jsonl`, `config.json`), so `gruesight turns ingest` and trace_check.py read it as they are."""
import argparse
import asyncio
import contextlib
import datetime
import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from urllib.parse import urlparse

import openai
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelRetryMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_mcp_adapters.tools import load_mcp_tools
from langchain_openai import ChatOpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Implementation

HERE = Path(__file__).resolve().parent
WRITER = "langchain/1"   # who wrote the log: the parser name of the stored turns
# provider: (base URL, key variable, extra request fields, what a request costs when the provider does not say)
PROVIDERS = {
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", {"usage": {"include": True}}, None),
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", None, 0.0),   # its trial service: rate limits, no charge
    "openai-chat": ("https://api.openai.com/v1", "OPENAI_API_KEY", None, None),
    "local": ("http://localhost:11434/v1", None, None, 0.0),
}
KEY_ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
UNSAFE_KEY_ENVS = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TERM", "IFS", "ENV", "BASH_ENV"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
NVIDIA_HOST = "integrate.api.nvidia.com"


def is_valid_key_env(name):
    return bool(KEY_ENV_RE.fullmatch(name)) and name not in UNSAFE_KEY_ENVS and not name.startswith(("LD_", "DYLD_", "PYTHON", "GRUESIGHT_"))


def url_host(url):
    return (urlparse(url).hostname or "").rstrip(".").lower()


def is_openrouter_host(url):
    host = url_host(url)
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")
# what the MCP server gets of our environment (players/codex/config.toml has the same list): never a key
SERVER_ENV = ("HOME", "PATH", "GRUESIGHT_WORKSPACE", "GRUESIGHT_ROLE", "GRUESIGHT_RUN", "GRUESIGHT_GAME", "GRUESIGHT_NOTEBOOK", "GRUESIGHT_NOTES_MODE", "GRUESIGHT_EXPERIENCE_SINCE_FORK",
              "GRUESIGHT_MEMORY_WRITE", "GRUESIGHT_NOTE_SOURCE", "GRUESIGHT_ADAPTER_STDERR")
MAX_TOOL_ERRORS = 5   # in a row, as in `gruesight play`
MODEL_TIMEOUT_SECS = 300
BAD_JSON = 'error[usage]: the arguments for `%s` are not valid JSON\nnothing ran\nfix: send one JSON object, e.g. {"action": "hold <button> 10"}'
STOPPED = "nothing ran: the session is over"


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def versions():
    """The installed versions of the pinned packages; refuses any that differ from pyproject.toml."""
    want = dict(d.split("==") for d in tomllib.loads((HERE / "pyproject.toml").read_text())["project"]["dependencies"])
    have = {n: importlib.metadata.version(n) for n in want}
    if have != want:
        raise SystemExit("play.py: the installed packages are not the pinned ones (run `make langchain`): %s" % {n: (have[n], v) for n, v in want.items() if have[n] != v})
    return have


def returned_reasoning(response):
    """The reasoning text of a Chat Completions reply (`reasoning_content`, or OpenRouter's `reasoning`), or None."""
    r = response if isinstance(response, dict) else response.model_dump()
    m = ((r.get("choices") or [{}])[0] or {}).get("message") or {}
    return next((t for t in (m.get("reasoning_content"), m.get("reasoning")) if isinstance(t, str) and t.strip()), None)


class Model(ChatOpenAI):
    """ChatOpenAI that says which model answered, and keeps the reasoning it returned. The base class fills in the requested name when a reply has none, and the relay must
    be able to tell the two apart; it drops the reasoning. That goes into `response_metadata`, which is never sent back."""

    def _create_chat_result(self, response, generation_info=None):
        out = super()._create_chat_result(response, generation_info)
        out.llm_output["model_name"] = response.get("model") if isinstance(response, dict) else getattr(response, "model", None)
        out.generations[0].message.response_metadata["reasoning"] = returned_reasoning(response)
        return out


def worth_retrying(e):
    """A busy or failing provider. ValueError, TypeError and KeyError are what ChatOpenAI raises for a reply that holds an error instead of an answer."""
    if isinstance(e, openai.APIStatusError):
        return e.status_code in (408, 409, 429) or e.status_code >= 500
    return isinstance(e, (openai.APIConnectionError, ValueError, TypeError, KeyError))


def last_rounds(messages, keep):
    """`history_steps`: the first message and the last `keep` rounds. A round is a model reply with the tool results after it and any user message just before it, so no result loses its call."""
    starts = [i for i, m in enumerate(messages) if isinstance(m, AIMessage)]
    if not keep or len(starts) <= keep:
        return messages
    at = starts[-keep]
    while at > 1 and isinstance(messages[at - 1], HumanMessage):
        at -= 1
    return messages[:1] + messages[at:] if at > 1 else messages


class Referee(AgentMiddleware):
    """The limits, the order of the tool calls and the record of one session."""

    def __init__(self, dir, model, max_turns, max_cost, unknown_cost, keep=None, playing=True, fresh=False, allow_paid=False, strict_cost=False, max_tokens=0):
        super().__init__()
        self.model, self.max_turns, self.max_cost, self.unknown_cost, self.keep = model, max_turns, max_cost, unknown_cost, keep
        self.allow_paid = allow_paid
        self.strict_cost = strict_cost or allow_paid
        self.max_tokens = max_tokens
        self.fresh = fresh   # an --ask: its record says so, because it is no part of the session (`load_session`)
        self.playing = playing   # false after the run: its tools then answer that it is closed, which ends nothing
        self.stop = self.open = self.envelope = None
        self.errors, self.attempts, self.models = 0, 0, {}
        self.totals = {"requests": 0, "acts": 0, "tool_errors": 0, "input_tokens": 0, "output_tokens": 0, "token_unknown_requests": 0, "cost_usd": 0.0, "cost_unknown_requests": 0}
        self.turn = asyncio.Condition()   # guards `done`: how many calls of the open reply have finished
        self.order, self.done = [], 0
        dir.mkdir(parents=True, exist_ok=True)
        self.log, self.transcript = (open(dir / n, "a", encoding="utf-8") for n in ("log.jsonl", "transcript.jsonl"))

    def say(self, **message):
        print(json.dumps({**message, **({"fresh": True} if self.fresh else {})}), file=self.transcript, flush=True)

    def flush(self):
        """Write the open reply's log line: it waits for the reply's tool calls."""
        if self.open:
            print(json.dumps(self.open), file=self.log, flush=True)
            self.open = None

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime):
        self.flush()
        if not self.stop:
            if self.strict_cost and self.totals["cost_unknown_requests"] > 0:
                self.stop = "cost_unknown"
            elif self.totals["requests"] >= self.max_turns:
                self.stop = "max_turns"
            elif self.max_cost > 0 and self.totals["cost_usd"] > self.max_cost:
                self.stop = "max_cost"
            elif self.max_tokens > 0 and self.totals["token_unknown_requests"] > 0:
                self.stop = "tokens_unknown"
            elif self.max_tokens > 0 and self.totals["input_tokens"] + self.totals["output_tokens"] > self.max_tokens:
                self.stop = "max_tokens"
        return {"jump_to": "end"} if self.stop else None

    async def awrap_model_call(self, request, handler):
        self.attempts += 1
        t0 = time.monotonic()
        reply = await handler(request.override(messages=last_rounds(request.messages, self.keep)))
        self.record(reply.result[0], round((time.monotonic() - t0) * 1000))
        return reply

    def record(self, m, latency_ms):
        meta = m.response_metadata
        usage, t, answered = meta.get("token_usage") or {}, self.totals, meta.get("model_name")
        tokens = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
        cost = usage.get("cost", self.unknown_cost)
        t["requests"] += 1
        t["input_tokens"] += tokens[0] or 0
        t["output_tokens"] += tokens[1] or 0
        t["token_unknown_requests"] += (tokens[0] is None or tokens[1] is None)
        t["cost_usd"] += cost or 0
        t["cost_unknown_requests"] += cost is None
        if answered:
            seen = self.models.setdefault(answered, {"inputTokens": 0, "outputTokens": 0})
            seen["inputTokens"] += tokens[0] or 0
            seen["outputTokens"] += tokens[1] or 0
        # the calls that could not be read come first, as `aafter_model` answers them before the others run; the reasoning goes into the log only: a later call is built from the transcript
        calls = [{"id": c["id"], "name": c["name"], "args": {"invalid_json": c["args"]}} for c in m.invalid_tool_calls] + [{"id": c["id"], "name": c["name"], "args": c["args"]} for c in m.tool_calls]
        self.say(role="assistant", text=m.text, calls=calls)
        self.open = {"turn": t["requests"], "t_wall": now(), "writer": WRITER, "model_requested": self.model, "model": answered, "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
                     "cost_usd": cost, "finish": meta.get("finish_reason"), "latency_ms": latency_ms, "retries": self.attempts - 1, "reasoning": meta.get("reasoning"), "calls": []}
        self.attempts, self.order, self.done = 0, [c["id"] for c in m.tool_calls], 0

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state, runtime):
        """Answer the calls whose arguments are not JSON: LangChain sets them aside, and the agent would end as if the model had called nothing."""
        m = state["messages"][-1]
        bad = [ToolMessage(BAD_JSON % c["name"], tool_call_id=c["id"], name=c["name"], status="error") for c in m.invalid_tool_calls]
        for b in bad:
            self.called(b, None)
        return {"messages": bad, **({} if m.tool_calls else {"jump_to": "model"})} if bad else None

    async def intercept(self, request, handler):
        """Around the MCP call itself: keep the machine envelope, which LangChain drops."""
        result = await handler(request)
        self.envelope = (result.meta or {}).get("gruesight/envelope")
        return result

    async def awrap_tool_call(self, request, handler):
        """LangGraph starts all calls of a reply at once, but a game takes one input at a time, in the order the model gave them."""
        c = request.tool_call
        async with self.turn:
            await self.turn.wait_for(lambda: self.done >= self.order.index(c["id"]))
            try:
                if self.stop:
                    return ToolMessage(STOPPED, tool_call_id=c["id"], name=c["name"], status="error")
                self.envelope = None
                result = await handler(request)
                self.called(result, self.envelope)
                return result
            finally:
                self.done += 1
                self.turn.notify_all()

    def called(self, result, envelope):
        failed, e = result.status == "error", envelope or {}
        self.open["calls"].append({"id": result.tool_call_id, "name": result.name, "is_error": failed, "envelope": envelope})
        self.say(role="tool", call_id=result.tool_call_id, name=result.name, text=result.text, is_error=failed)
        self.errors = self.errors + 1 if failed else 0
        self.totals["tool_errors"] += failed
        self.totals["acts"] += result.name == "step" and not failed
        if self.playing and (e.get("closed") is True or (e.get("error") or {}).get("code") == "run_closed"):
            self.stop = "run_closed"
        elif self.errors >= MAX_TOOL_ERRORS:
            self.stop = "max_tool_errors"


def gruesight(*args):
    return subprocess.run([os.environ["GRUESIGHT_BIN"], *args], capture_output=True, text=True, check=True).stdout


def run_config(run):
    try:
        return tomllib.loads((run / "config.toml").read_text())
    except FileNotFoundError:
        return {}


def session_id(run):
    return "langchain-" + (run / "run.id").read_text().strip()


def earlier(run, record):
    """The record folders of the session so far: the play, the note method's calls when a probe asks after them, and this folder's own (a second call)."""
    return [d for d in dict.fromkeys([run / "play", run / "cycle" / "note", record]) if (d / "transcript.jsonl").exists()]


def load_session(folders):
    """(system prompt, messages) of the session, from its transcripts. Every call gets an answer: a call the player's session ended before is said not to have run."""
    system, messages, open_calls = None, [], {}

    def close():
        messages.extend(ToolMessage(STOPPED, tool_call_id=i, name=n, status="error") for i, n in open_calls.items())
        open_calls.clear()

    for d in folders:
        for m in map(json.loads, (d / "transcript.jsonl").read_text().splitlines()):
            if m.get("fresh"):   # a note method may ask a fresh question between two resumes, into the same folder
                continue
            if m["role"] == "tool":
                if open_calls.pop(m["call_id"], None) is None:
                    raise SystemExit("play.py: %s has a tool result without its call (were the replies not kept?): there is no session to continue" % d)
                messages.append(ToolMessage(m["text"], tool_call_id=m["call_id"], name=m["name"], status="error" if m["is_error"] else "success"))
                continue
            close()
            if m["role"] == "system":
                system = m["text"]
            elif m["role"] == "user":
                messages.append(HumanMessage(m["text"]))
            else:
                bad = [c for c in m["calls"] if set(c["args"]) == {"invalid_json"}]
                messages.append(AIMessage(m["text"], tool_calls=[{"id": c["id"], "name": c["name"], "args": c["args"]} for c in m["calls"] if c not in bad],
                                          invalid_tool_calls=[{"id": c["id"], "name": c["name"], "args": c["args"]["invalid_json"], "error": None} for c in bad]))
                open_calls.update((c["id"], c["name"]) for c in m["calls"])
    close()
    if system is None or not any(isinstance(m, AIMessage) for m in messages):
        raise SystemExit("play.py: the run has no recorded session to continue")
    return system, messages


async def talk(a, ref, tools, system, messages, text, key_env):
    """Send `text` and let the agent work until it calls no more tools or the referee stops it. Returns the whole conversation."""
    base, _, extra, _ = PROVIDERS[a.provider]
    model = Model(model=a.model, base_url=a.base_url or base, api_key=os.environ.get(key_env or "") or "none", timeout=MODEL_TIMEOUT_SECS, max_retries=0, extra_body=extra, use_responses_api=False)
    retry = ModelRetryMiddleware(max_retries=9, retry_on=worth_retrying, on_failure="error", initial_delay=a.retry_delay, max_delay=120)
    agent = create_agent(model, tools, system_prompt=system, middleware=[retry, ref])
    ref.say(role="user", text=text)
    # LangGraph's own step limit must never end a session: `max_turns` does
    out = await agent.ainvoke({"messages": [*messages, HumanMessage(text)]}, {"recursion_limit": 10 * a.max_turns + 100})
    ref.flush()
    if not ref.stop and ref.strict_cost and ref.totals["cost_unknown_requests"] > 0:
        ref.stop = "cost_unknown"
    elif not ref.stop and ref.max_tokens > 0 and ref.totals["token_unknown_requests"] > 0:
        ref.stop = "tokens_unknown"
    elif not ref.stop and ref.max_tokens > 0 and ref.totals["input_tokens"] + ref.totals["output_tokens"] > ref.max_tokens:
        ref.stop = "max_tokens"
    return out["messages"]


@contextlib.asynccontextmanager
async def server(ref, info, *args):
    """(the server's instructions, its tools as LangChain tools) of `gruesight mcp` for this process's GRUESIGHT_* binding."""
    env = {k: os.environ[k] for k in SERVER_ENV if os.environ.get(k)}
    me = Implementation(name="langchain", version=info["versions"]["langchain"])
    async with stdio_client(StdioServerParameters(command=os.environ["GRUESIGHT_BIN"], args=["mcp", *args], env=env)) as pipes, ClientSession(*pipes, client_info=me) as session:
        instructions = (await session.initialize()).instructions
        tools = await load_mcp_tools(session, tool_interceptors=[ref.intercept])
        info["tools"] = [t.name for t in tools]
        yield instructions, tools


async def play(a, run, ref, info, key_env):
    """Play until the run closes, a limit is hit or the model stops; returns why. `info` collects what config.json records about the session."""
    # the system prompt is the one renderer's; its notebook line follows the note tools the server offers for the same two variables
    reads = bool(os.environ.get("GRUESIGHT_NOTEBOOK"))
    prompt = json.loads(gruesight("prompt", "--transport", "mcp", "--acts", "1", "--run", str(run), "--json", *["--notebook-read"] * reads,
                                  *["--notebook-write"] * (reads and os.environ.get("GRUESIGHT_MEMORY_WRITE") != "off")))
    prompt.update(user=a.prompt, user_sha256=sha(a.prompt))
    recorded = run / "play" / "prompt.json"   # `gruesight mcp` copies it into the run's surface.json
    recorded.write_text(json.dumps(prompt))
    before = set((run / "cycle").glob("surface*.json"))
    async with server(ref, info, "--client-model", a.model, "--prompt-json", str(recorded)) as (instructions, tools):
        # other MCP clients show the model the server's instructions (the retry rule, the budget when the run tells it); LangChain leaves them out
        system = prompt["system"] + "\n\n" + instructions
        info.update(template_id=prompt["template_id"], system_sha256=sha(system), user_sha256=prompt["user_sha256"], resumes=0)
        ref.say(role="system", text=system)
        messages = await talk(a, ref, tools, system, [], a.prompt, key_env)
        # the model stopped calling tools: gruesight asks it to go on until the run is over, by the rule every player gets
        while not ref.stop and (text := gruesight("resume-prompt", str(run)).strip()):
            info["resumes"] += 1
            messages = await talk(a, ref, tools, system, messages, text, key_env)
    for f in set((run / "cycle").glob("surface*.json")) - before:
        gruesight("surface-fill", str(f), "--tool-names-seen", ",".join(info["tools"]), "--source", "the tools given to create_agent", "--client-json", json.dumps({"provider": a.provider, **info["versions"]}))
    return ref.stop or ("model_done" if ref.totals["acts"] else "no_tool_calls")


async def resume(a, run, ref, info, folders, key_env):
    """Continue the player's session with one more message, with the tools its role has now (after a run: the notes)."""
    if a.resume != session_id(run):
        raise SystemExit("play.py: %s is not this run's session" % a.resume)
    system, messages = load_session(folders)
    async with server(ref, info, "--client-model", a.model) as (_, tools):
        await talk(a, ref, tools, system, messages, a.prompt, key_env)
    return ref.stop or "model_done"


async def ask(a, ref, key_env):
    """A fresh question: no session, no tools, nothing but the prompt."""
    return (await talk(a, ref, [], None, [], a.prompt, key_env))[-1].text


def main():
    if sys.argv[1:] == ["--check"]:   # the start gate asks this before a run is made
        return print(json.dumps(versions()))
    p = argparse.ArgumentParser()
    p.add_argument("--provider", required=True, choices=PROVIDERS)
    p.add_argument("--model", required=True)
    p.add_argument("--base-url")
    p.add_argument("--api-key-env")
    p.add_argument("--max-turns", type=int, required=True)
    p.add_argument("--max-cost-usd", type=float, required=True)
    p.add_argument("--max-tokens", type=int, default=0)
    p.add_argument("--allow-unknown-cost", action="store_true", help="openai-chat with --max-tokens: a reply with no cost does not stop the session")
    p.add_argument("--allow-paid", action="store_true")
    p.add_argument("--prompt", required=True)
    p.add_argument("--retry-delay", type=float, default=2.0, help="seconds before the first retry of a model call; it doubles up to two minutes")
    p.add_argument("--resume", metavar="SESSION", help="continue the session of the run's player with this prompt")
    p.add_argument("--ask", action="store_true", help="a fresh question with no tools and no run")
    a = p.parse_args()
    # the money and key rules of `gruesight play`, before anything is sent
    if a.base_url and a.provider != "openrouter" and is_openrouter_host(a.base_url):
        raise SystemExit("play.py: use --provider openrouter for openrouter.ai so OpenRouter's paid-model spend guard applies")
    if a.base_url and a.provider == "local" and url_host(a.base_url) not in LOOPBACK_HOSTS:
        raise SystemExit("play.py: --base-url for provider local must be a loopback host (localhost, 127.0.0.1, ::1); use openai-chat for remote servers")
    if a.base_url and a.provider == "nvidia" and url_host(a.base_url) != NVIDIA_HOST:
        raise SystemExit("play.py: provider nvidia only allows %s (use openai-chat for other hosts)" % NVIDIA_HOST)
    if a.provider == "local" and a.api_key_env is not None:
        raise SystemExit("play.py: --api-key-env is not allowed for provider local; use openai-chat for authenticated endpoints")
    if a.base_url and a.provider == "openai-chat" and not a.api_key_env:
        raise SystemExit("play.py: --base-url with --provider openai-chat requires --api-key-env VAR so the default key is not sent to another host")
    if a.api_key_env is not None and not is_valid_key_env(a.api_key_env):
        raise SystemExit("play.py: --api-key-env must be a safe uppercase env var name like DEEPSEEK_API_KEY (never a raw key)")
    if a.provider == "openrouter" and not a.model.endswith(":free") and not (a.allow_paid and a.max_cost_usd > 0):
        raise SystemExit("play.py: %s is not a `:free` model; a paid one needs --allow-paid and --max-cost-usd above 0" % a.model)
    if a.allow_unknown_cost and not (a.provider == "openai-chat" and a.max_tokens > 0):
        raise SystemExit("play.py: --allow-unknown-cost is for --provider openai-chat with --max-tokens above 0, so that something still caps spend")
    key = a.api_key_env if a.api_key_env is not None else PROVIDERS[a.provider][1]
    if key and not os.environ.get(key):
        raise SystemExit("play.py: %s is not set" % key)
    record = Path(os.environ["GRUESIGHT_RECORD"]).resolve() if a.resume or a.ask else None   # <run>/cycle/note or probe
    run = record.parents[1] if record else Path(os.environ["GRUESIGHT_RUN"]).resolve()
    record = record or run / "play"
    info, cfg, started = {"versions": versions()}, run_config(run), now()
    folders = earlier(run, record) if a.resume else []
    segments = {d: json.loads((d / "config.json").read_text())["segments"] if (d / "config.json").exists() else [] for d in {record, *folders}}
    strict_cost = a.allow_paid or (a.max_cost_usd > 0 and a.provider == "openai-chat" and not a.allow_unknown_cost)
    ref = Referee(record, a.model, a.max_turns, a.max_cost_usd, PROVIDERS[a.provider][3], keep=(cfg.get("store") or {}).get("history_steps"), playing=not (a.resume or a.ask), fresh=a.ask, allow_paid=a.allow_paid, strict_cost=strict_cost, max_tokens=a.max_tokens)
    answer = None
    try:
        if a.ask:
            answer = asyncio.run(ask(a, ref, key))
            stop = ref.stop or "model_done"
        else:
            stop = asyncio.run(resume(a, run, ref, info, folders, key) if a.resume else play(a, run, ref, info, key))
    except (Exception, SystemExit) as e:
        while isinstance(e, BaseExceptionGroup):   # the MCP client's task groups wrap what went wrong
            e = e.exceptions[0]
        ref.flush()
        stop = "error: %s: %s" % (type(e).__name__, str(e)[:500])
        print("play.py: " + stop, file=sys.stderr)
    t = ref.totals
    before = [s["totals"] for d in folders for s in segments[d] if not s.get("fresh")]   # a resumed session's total is cumulative, as Claude Code's is: note_method.py takes the step from the total before
    segments[record].append({"writer": WRITER, "provider": a.provider, "base_url": a.base_url or PROVIDERS[a.provider][0], "api_key_env": key, "model_requested": a.model, "models_reported": sorted(ref.models),
                             "max_turns": a.max_turns, "max_cost_usd": a.max_cost_usd, "max_tokens": a.max_tokens, "allow_unknown_cost": a.allow_unknown_cost, "allow_paid": a.allow_paid, "history_steps": ref.keep, "started": started, "ended": now(), "stop_reason": stop,
                             "totals": t, **({"fresh": True} if a.ask else {}), **info})
    (record / "config.json").write_text(json.dumps({"segments": segments[record]}, indent=1) + "\n")
    tokens_unknown = stop == "tokens_unknown" or (a.max_tokens > 0 and any(s.get("token_unknown_requests") for s in [*before, t]))
    failed = stop.startswith("error") or tokens_unknown
    missing = any(s["cost_unknown_requests"] for s in [*before, t])
    unknown = tokens_unknown or (missing and not a.allow_unknown_cost) or (failed and not t["requests"])
    out = {"type": "result", "subtype": "error_during_execution" if failed else "error_max_turns" if stop == "max_turns" else "success",
           "total_cost_usd": None if unknown else round(sum(s["cost_usd"] for s in [*before, t]), 9), "num_turns": t["requests"], "stop_reason": stop, "is_error": failed}
    if a.allow_unknown_cost:   # total_cost_usd is what was reported; this says whether that is all of it
        out["cost_reported"] = not unknown and not missing and any(s["requests"] for s in [*before, t])
    if not a.ask:
        out["session_id"] = session_id(run)
    if answer is not None:
        out["result"] = answer
    if ref.models:
        out["modelUsage"] = ref.models
    print(json.dumps(out))


if __name__ == "__main__":
    main()
