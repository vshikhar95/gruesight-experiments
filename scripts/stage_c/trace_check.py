#!/usr/bin/env python3
"""Did the player use anything but the game's tools? (stdlib only)
usage: trace_check.py RUN CONNECTOR [--steps N]
       -> one JSON line {"ok", "problems", "calls", "files"}; exit 0 when ok, 1 when not

Run after every experiment run, for every kind of player, on the trace the player's own client wrote, before the ledger row: anything
but `ok` makes the row INVALID_trace. Every requested call counts, also one that was refused or failed: the player tried.
It is an allowlist of tools, not a search for forbidden paths, and it reads the raw files itself instead of the stored `turn_calls`, so a
mistake in `gruesight turns ingest` cannot hide a call. No trace, an empty one, one that cannot be read in full, or one with fewer step
calls than the run has steps is a failure too: a check that passes on nothing proves nothing.
Limit: it sees what the client records. It detects, it does not prevent.

  connector     files (in RUN)
  tool-loop, langchain   play/log.jsonl, play/transcript.jsonl
  codex-cli     cycle/codex/codex.jsonl, cycle/codex/rollout-*.jsonl (with the calls inside `exec` scripts)
  claude-cli    cycle/agent-otel.jsonl, and the client's own session file under ~/.claude when it is there: it also records an
                attempt to call a tool that was never offered, which the OTel events do not
The note method's and the probe's calls: cycle/note and cycle/probe, two folders like the player's own, for tool-loop, langchain and codex-cli; cycle/note-otel.jsonl and cycle/probe-otel.jsonl for claude-cli. There must be a record when
there were calls."""
import argparse, glob, json, os, re, sys

NOTE_TOOLS = {"save_note", "replace_note", "withdraw_note", "list_notes", "note", "notes"}   # after the run: a note method's resumed session has these, a fresh call has none. `withdraw_note`, `note` and `notes` are the names in runs made before 2026-12-30
GAME_TOOLS = {"step", "look", "help"} | NOTE_TOOLS
SERVERS = ("gruesight", "playtrace")
# Tools of the client itself that reach neither a file nor the network, each exempted by name after it was seen in a real trace.
CODEX_HARMLESS = {"clock__curr_time"}
# Codex's own questions "what resources do the MCP servers offer?" (owner, 2026-12-29: an exception to "any tool use outside the game tools"). gruesight offers none, so the answer is an empty list.
# Only a call recorded with exactly this answer passes, and it stays in `calls` under the name below; a list with anything in it, an error, a call without a recorded answer and `read_mcp_resource` do not.
CODEX_LISTS = {"list_mcp_resources": {"resources": []}, "list_mcp_resource_templates": {"resourceTemplates": []}}
NOTHING_LISTED = {n: n + " (nothing listed)" for n in CODEX_LISTS}
# What a Codex event stream holds besides tool calls. A kind that is not listed (command_execution, file_change, web_search, a later one) is a problem.
CODEX_ITEMS = {"agent_message", "reasoning", "error", "hook_prompt"}   # hook_prompt: our Stop hook said to go on
ROLLOUT_ITEMS = {"UserMessage", "HookPrompt", "AgentMessage", "Reasoning", "ContextCompaction"}
ROLLOUT_RESPONSES = {"message", "reasoning"}


class Unreadable(Exception):
    pass


def jsonl(path):
    """Every line of the file as an object; anything else is Unreadable."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                line = line.strip("\0 \t\r\n")   # a file cut off while it was written is padded with NULs
                if line:
                    out.append(json.loads(line))
                    if not isinstance(out[-1], dict):
                        raise ValueError("line %d is not an object" % i)
    except (OSError, ValueError) as e:
        raise Unreadable("%s: %s" % (os.path.basename(path), e)) from None
    if not out:
        raise Unreadable("%s is empty" % os.path.basename(path))
    return out


def game_tool(name):
    """`step` for `mcp__gruesight__step` (or legacy `mcp__playtrace__step`); any other name unchanged."""
    for s in SERVERS:
        prefix = "mcp__%s__" % s
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


# ---- one reader per trace format: each returns the names of the calls, a game tool without its prefix

def tool_loop(run, folder="play"):
    log = jsonl(os.path.join(run, folder, "log.jsonl"))
    names = [c.get("name") for t in log for c in t.get("calls") or []]
    asked = [c.get("name") for m in jsonl(os.path.join(run, folder, "transcript.jsonl")) if m.get("role") == "assistant" for c in m.get("calls") or []]
    # the transcript also has the calls of a reply the loop stopped in the middle of; it has none for a model whose replies may not be stored
    return names + [n for n in asked if n not in GAME_TOOLS]


def _attrs(items):
    out = {}
    for a in items or []:
        v = a.get("value") or {}
        out[a.get("key")] = next(iter(v.values()), None)
    return out


def claude_otel(path):
    names, requests, by_id = [], 0, set()
    for batch in jsonl(path):
        for rl in batch.get("resourceLogs") or []:
            for sl in rl.get("scopeLogs") or []:
                for rec in sl.get("logRecords") or []:
                    a = _attrs(rec.get("attributes"))
                    event = str(a.get("event.name") or (rec.get("body") or {}).get("stringValue") or "").removeprefix("claude_code.")
                    requests += event == "api_request"
                    if event not in ("tool_decision", "tool_result"):
                        continue
                    i = a.get("tool_use_id")
                    if i and i in by_id:   # a call has both events, except a refused one
                        continue
                    by_id.add(i)
                    names.append(_claude_name(a))
    if not requests:
        raise Unreadable("%s has no model request" % os.path.basename(path))
    return names


def _claude_name(a):
    name = str(a.get("tool_name") or "unknown")
    if name == "mcp_tool":
        try:
            p = json.loads(a.get("tool_parameters") or "{}")
            name = "mcp__%s__%s" % (p["mcp_server_name"], p["mcp_tool_name"])
        except (ValueError, KeyError, TypeError):
            pass
    return game_tool(name)


def claude_sessions(ids, home):
    """The tools named in the client's own session files, and the files found. Only names are read."""
    names, files = [], []
    for sid in sorted(ids):
        if not re.fullmatch(r"[\w-]+", sid):
            raise Unreadable("session id %r" % sid)
        for path in glob.glob(os.path.join(glob.escape(home), "projects", "*", sid + ".jsonl")):
            files.append(path)
            for d in jsonl(path):
                m = d.get("message")
                content = m.get("content") if isinstance(m, dict) else None
                if d.get("type") == "assistant" and isinstance(content, list):
                    names += [game_tool(str(c.get("name"))) for c in content if isinstance(c, dict) and str(c.get("type")).endswith("tool_use")]
    return names, files


def _session_ids(run):
    try:
        with open(os.path.join(run, "cycle", "claude.json"), encoding="utf-8") as f:
            sid = json.load(f).get("session_id")
    except (OSError, ValueError, AttributeError):
        sid = None
    return {sid} if isinstance(sid, str) and sid else set()


def strip_js(src):
    """The script without its comments and quoted strings. Template literals stay (they can hold code). None when a string does not end."""
    out, i = [], 0
    while i < len(src):
        c = src[i]
        if src.startswith("//", i):
            i = src.find("\n", i) if "\n" in src[i:] else len(src)
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            if end < 0:
                return None
            i = end + 2
        elif c in "\"'":
            j = i + 1
            while j < len(src) and src[j] != c:
                if src[j] == "\n":
                    return None
                j += 2 if src[j] == "\\" else 1
            if j >= len(src):
                return None
            out.append(c + c)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def script_tools(src):
    """The tools an `exec` script names. A script that reaches `tools` in any way but `tools.<name>` could call anything: it is reported as such.
    `ALL_TOOLS` is allowed: it is a list of names and descriptions with nothing in it to call (scripts/probe_codex_isolation.py checks that), and Codex likes to read it first."""
    names = [game_tool(n) for n in re.findall(r"\btools\s*\??\.\s*([A-Za-z_$][\w$]*)", src)]   # in the whole text, so a name in a string counts too
    code = strip_js(src)
    if code is None:
        return names + ["exec (a script that cannot be read)"]
    if re.search(r"\btools\b(?!\s*(\?\s*)?\.\s*[A-Za-z_$])", code) or re.search(r"\b(eval|Function|globalThis|import)\b", code):
        names.append("exec (a script that can reach any tool)")
    return names


def nothing_listed(item):
    """The finished item is one of CODEX_LISTS and its recorded answer is the empty list."""
    r = item.get("result") if isinstance(item.get("result"), dict) else {}
    content = r.get("content")
    if item.get("server") != "codex" or item.get("tool") not in CODEX_LISTS or r.get("isError") or item.get("error") or not isinstance(content, list) or len(content) != 1:
        return False
    try:
        return json.loads(content[0]["text"]) == CODEX_LISTS[item["tool"]]
    except (ValueError, KeyError, TypeError):
        return False


def codex(run, folder="cycle/codex"):
    d = os.path.join(run, folder)
    names, steps = [], 0
    for e in jsonl(os.path.join(d, "codex.jsonl")):
        it = e.get("item")
        if e.get("type") != "item.completed" or not isinstance(it, dict) or it.get("type") in CODEX_ITEMS:
            continue
        if it.get("type") == "mcp_tool_call":
            n = game_tool("mcp__%s__%s" % (it.get("server"), it.get("tool")))
            if n not in GAME_TOOLS and not nothing_listed(it):   # the game's own calls are counted from the rollout
                names.append(n)
        else:
            names.append(str(it.get("type")))
    rollouts = sorted(glob.glob(os.path.join(glob.escape(d), "rollout-*.jsonl")))
    if not rollouts:
        raise Unreadable("no rollout-*.jsonl")
    responses, seen, lists = 0, set(), {n: [] for n in CODEX_LISTS}
    for path in rollouts:
        for e in jsonl(path):
            p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
            kind = str(p.get("type"))
            if e.get("type") == "token_usage_record":
                responses += 1
            elif e.get("type") == "response_item" and not kind.endswith("_output") and kind not in ROLLOUT_RESPONSES:
                if kind == "custom_tool_call" and p.get("name") == "exec":
                    names += [n for n in script_tools(str(p.get("input"))) if n not in GAME_TOOLS]   # a call that ran is an item below
                else:
                    names.append(str(p.get("name") or kind))
            elif e.get("type") == "event_msg" and kind == "item_completed":
                it = p.get("item") if isinstance(p.get("item"), dict) else {}
                if it.get("type") == "McpToolCall":
                    if it.get("id") not in seen:   # a resumed session's file repeats the earlier one
                        seen.add(it.get("id"))
                        if it.get("server") == "codex" and it.get("tool") in lists:
                            lists[it["tool"]].append(nothing_listed(it))
                        if nothing_listed(it):
                            names.append(NOTHING_LISTED[it["tool"]])
                            continue
                        names.append(game_tool("mcp__%s__%s" % (it.get("server"), it.get("tool"))))
                elif it.get("type") not in ROLLOUT_ITEMS:
                    names.append(str(it.get("type")))
    if not responses:
        raise Unreadable("the rollout has no model response")
    # a script names a tool without its answer: as many names pass as there are answers on record, and none when an answer was not the empty list
    left, out = {n: len(empty) if all(empty) else 0 for n, empty in lists.items()}, []
    for n in names:
        if left.get(n):
            left[n] -= 1
        elif n not in CODEX_HARMLESS:
            out.append(n)
    return out


# ---- the check

def check(run, connector, steps=0, after_calls=None, home=None):
    """`steps`: how many the run has. `after_calls`: how many model calls the note method and the probe made, as {"note": n, "probe": n}."""
    problems, files, calls = [], [], {}
    home = home or os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")

    def take(who, names, allowed):
        for n in map(str, names):
            calls[n] = calls.get(n, 0) + 1
        problems.extend("%s: %s" % (who, n) for n in sorted(set(map(str, names)) - allowed - set(NOTHING_LISTED.values())))

    def read(who, allowed, f, *a):
        try:
            names = f(*a)
        except Unreadable as e:
            problems.append("%s: no usable trace: %s" % (who, e))
            return None
        take(who, names, allowed)
        return names

    if connector in ("rig", "tool-loop", "langchain"):
        files += ["play/log.jsonl", "play/transcript.jsonl"]
        names = read("player", GAME_TOOLS, tool_loop, run)
    elif connector == "codex-cli":
        files += ["cycle/codex"]
        names = read("player", GAME_TOOLS, codex, run)
    elif connector == "claude-cli":
        files += ["cycle/agent-otel.jsonl"]
        names = read("player", GAME_TOOLS, claude_otel, os.path.join(run, "cycle", "agent-otel.jsonl"))
        try:   # its game calls are already counted; the note method may have resumed the same session
            extra, found = claude_sessions(_session_ids(run), home)
            take("player's session file", [n for n in extra if n not in GAME_TOOLS], GAME_TOOLS)
            files += ["the client's session file"] * bool(found)
        except Unreadable as e:
            problems.append("player's session file: %s" % e)
    else:
        problems.append("no trace reader for the connector %r" % connector)
        names = None
    if names is not None and names.count("step") < steps:
        problems.append("player: the trace has %d step calls and the run has %d steps: it is not complete" % (names.count("step"), steps))
    for who in ("note", "probe"):
        own = {"rig": tool_loop, "tool-loop": tool_loop, "langchain": tool_loop, "codex-cli": codex}.get(connector)
        f = ("cycle/%s" if own else "cycle/%s-otel.jsonl") % who
        if (after_calls or {}).get(who) or os.path.exists(os.path.join(run, f)):
            files.append(f)
            read(who, NOTE_TOOLS, *((own, run, f) if own else (claude_otel, os.path.join(run, f))))
    return {"ok": not problems, "problems": problems, "calls": dict(sorted(calls.items())), "files": files}


def main(argv=None):
    p = argparse.ArgumentParser(usage="trace_check.py RUN CONNECTOR [--steps N]")
    p.add_argument("run")
    p.add_argument("connector")
    p.add_argument("--steps", type=int, default=0)
    a = p.parse_args(argv)
    r = check(a.run, a.connector, a.steps)
    print(json.dumps(r))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
