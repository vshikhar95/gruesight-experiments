#!/usr/bin/env python3
"""The stub child's MCP client (stdlib only): plays like `claude -p` does, without a model. It starts the connector the way the profile's `.mcp.json`
says (the same `command` and `args`, `${VAR:-default}` expanded from the environment), speaks JSON-RPC over its stdio, and calls the tools a script
tells it to. It prints one result JSON shaped like the real CLI's `--output-format json` line (`session_id`, `num_turns`, `modelUsage`,
`total_cost_usd`, `subtype`, `result`) and exits like the CLI does.
usage: stub_mcp.py PROFILE_DIR SCRIPT.json
SCRIPT: {"steps": N|null, "early": N|null, "max_turns": bool, "past_budget": bool, "notes": N, "reflect_notes": N, "turn_cap": N, "action": str,
         "model": str, "cost": number|null, "sid": str|null, "result": str, "log": path}
  steps         play until the connector says the run is closed (the budget), at most N calls when N is a number; null = until closed
  early         stop after this many step calls without being told the run is over (a player that gives up)
  max_turns     report subtype error_max_turns after the steps (exit 1), as the CLI does when it hits --max-turns
  past_budget   after the run closed, send one more step and record that it was refused
  notes         `save_note` calls during play (only when the server lists the tool)
  reflect_notes `save_note` calls, then stop (the reflect role: only the note tools exist)
  bad_tool      the trace also has a call to this tool, which is not one of the game's (nothing is called)
  no_trace      write no trace
  log           a file the stub appends one JSON line per tool call to (name, arguments, is_error, text)
It also leaves the trace the player's real client would leave in the run directory (`write_trace`): the relay stores the model turns from it
and checks it (trace_check.py)."""
import json, os, re, subprocess, sys, time


def write_trace(run, provider, reflect, sc, calls):
    """The run's trace in the format of the connector that GRUESIGHT_PROVIDER names, one model response per call: the tool loop's own log, a Codex
    rollout, or Claude Code's OTLP events (also for the reflect role, whichever player it follows)."""
    if sc.get("no_trace"):
        return
    calls = calls + ([{"id": "stub-bad", "name": sc["bad_tool"], "args": {}, "err": True, "text": "no such tool", "env": None, "bad": True}] if sc.get("bad_tool") else [])
    model = sc.get("model")
    now = lambda: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())

    def put(path, rows):
        os.makedirs(os.path.dirname(os.path.join(run, path)), exist_ok=True)
        with open(os.path.join(run, path), "a") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
    if provider in ("openrouter", "local") and not reflect:
        put("play/log.jsonl", [{"turn": i, "t_wall": now(), "model": model, "usage": {"input_tokens": 10, "output_tokens": 2}, "cost_usd": 0, "finish": "tool_calls", "latency_ms": 1,
                                "calls": [{"id": c["id"], "name": c["name"], "is_error": c["err"], "envelope": c["env"]}]} for i, c in enumerate(calls)])
        put("play/transcript.jsonl", [m for c in calls for m in ({"role": "assistant", "text": "", "calls": [{"id": c["id"], "name": c["name"], "args": c["args"]}]},
                                                                 {"role": "tool", "call_id": c["id"], "name": c["name"], "text": c["text"], "is_error": c["err"]})])
    elif provider == "openai" and not reflect:
        rows = [{"type": "session_meta", "payload": {"cli_version": "0.163.0"}}, {"type": "turn_context", "payload": {"model": model}}]
        for i, c in enumerate(calls):
            script = "text(await tools.%s%s(%s));" % ("" if c.get("bad") else "mcp__gruesight__", c["name"], json.dumps(c["args"]))
            rows.append({"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": script, "call_id": c["id"]}})
            if not c.get("bad"):
                rows.append({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "McpToolCall", "id": c["id"], "server": "gruesight", "tool": c["name"], "arguments": c["args"],
                             "status": "failed" if c["err"] else "completed", "result": {"content": [{"type": "text", "text": c["text"]}], "isError": c["err"], "_meta": {"gruesight/envelope": c["env"]}}}}})
            rows.append({"type": "token_usage_record", "timestamp": now(), "payload": {"response_id": "resp-%d" % i, "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 2}}})   # in a fast game Codex writes a response's usage after its calls have finished
        put("cycle/codex/rollout-stub.jsonl", rows)
        put("cycle/codex/codex.jsonl", [{"type": "thread.started", "thread_id": "stub"}, {"type": "turn.completed"}])
    else:
        t, recs = time.time_ns(), []

        def event(name, **a):
            kv = [{"key": k, "value": {"intValue": str(v)} if isinstance(v, int) else {"stringValue": v}} for k, v in dict(a, **{"event.name": name, "session.id": sc.get("sid") or "none"}).items()]
            recs.append({"timeUnixNano": str(t + len(recs) * 1000000), "body": {"stringValue": "claude_code." + name}, "attributes": kv})
        for i, c in enumerate(calls):
            req = "req-%d-%d" % (os.getpid(), i)
            event("api_request", request_id=req, model=model or "", input_tokens=10, output_tokens=2, cache_read_tokens=0, cost_usd_micros=0, duration_ms=1)
            tool = {"tool_name": c["name"]} if c.get("bad") else {"tool_name": "mcp_tool", "tool_parameters": json.dumps({"mcp_server_name": "gruesight", "mcp_tool_name": c["name"]})}
            event("tool_result", request_id=req, tool_use_id=c["id"], success="false" if c["err"] else "true", duration_ms=1, tool_input=json.dumps(c["args"]), **tool)
        event("api_request", request_id="req-%d-end" % os.getpid(), model=model or "", input_tokens=10, output_tokens=2, cache_read_tokens=0, cost_usd_micros=0, duration_ms=1)
        event("assistant_response", request_id="req-%d-end" % os.getpid(), response=sc.get("result", "played"))
        put("cycle/note-otel.jsonl" if reflect else "cycle/agent-otel.jsonl",
            [{"resourceLogs": [{"resource": {"attributes": [{"key": "service.version", "value": {"stringValue": "stub"}}]}, "scopeLogs": [{"logRecords": recs}]}]}])


def expand(s, env):
    return re.sub(r"\$\{(\w+)(?::-([^}]*))?\}", lambda m: env.get(m.group(1)) or (m.group(2) or ""), s)


class Client:
    def __init__(self, profile, env):
        cfg = json.load(open(os.path.join(profile, ".mcp.json")))["mcpServers"]["gruesight"]
        argv = [expand(cfg["command"], env)] + [expand(a, env) for a in cfg.get("args", [])]
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True)
        self.next, self.calls = 1, []
        self.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "stub", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.tools = [t["name"] for t in self.request("tools/list", {})["tools"]]

    def send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def request(self, method, params):
        i = self.next
        self.next += 1
        self.send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise SystemExit("stub_mcp: the connector closed its output")
            m = json.loads(line)
            if m.get("id") == i:
                if "error" in m:
                    return {"isError": True, "content": [{"type": "text", "text": m["error"].get("message", "")}]}
                return m["result"]

    def call(self, name, args):
        i = "toolu_stub_%d_%d" % (os.getpid(), self.next)
        r = self.request("tools/call", {"name": name, "arguments": args, "_meta": {"claudecode/toolUseId": i}})
        err, text = bool(r.get("isError")), "".join(c.get("text", "") for c in r.get("content", []))
        self.calls.append({"id": i, "name": name, "args": args, "err": err, "text": text, "env": (r.get("_meta") or {}).get("gruesight/envelope")})
        return err, text

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


def main(profile, script):
    sc = json.load(open(script))
    env = dict(os.environ, **({"CLAUDE_CODE_SESSION_ID": sc["sid"]} if sc.get("sid") else {}))   # Claude Code gives its MCP servers its session id
    c = Client(profile, env)
    log = open(sc["log"], "a") if sc.get("log") else None
    calls = 0
    state = {"closed": False}

    def tool(name, args):
        nonlocal calls
        calls += 1
        err, text = c.call(name, args)
        if log:
            log.write(json.dumps({"tool": name, "arguments": args, "is_error": err, "text": text}) + "\n")
            log.flush()
        return err, text
    subtype = "success"
    if "step" in c.tools:
        tool("look", {})
        for i in range(sc.get("notes", 0)):
            if "save_note" in c.tools:
                tool("save_note", {"text": "stub note %d" % i})
        limit, n = sc.get("steps"), 0
        stop = sc.get("early")
        while stop is None or n < stop:
            if limit is not None and n >= limit:
                break
            err, text = tool("step", {"action": sc.get("action", "hold right 5")})
            n += 1
            if not err and re.search(r"(^|\n)closed\b", text) or (err and "closed" in text):
                state["closed"] = True
                break
            if err:
                break
            if calls >= sc.get("turn_cap", 10**9):   # the CLI stops at --max-turns
                subtype = "error_max_turns"
                break
        if sc.get("past_budget") and state["closed"]:
            tool("step", {"action": "hold right 5"})
    else:   # a role without step (reflect): note and notes only
        if "list_notes" in c.tools:
            tool("list_notes", {})
        for i in range(sc.get("reflect_notes", 0)):
            tool("save_note", {"text": "reflect note %d" % i})
    if sc.get("max_turns"):
        subtype = "error_max_turns"
    c.close()
    write_trace(env["GRUESIGHT_RUN"], env.get("GRUESIGHT_PROVIDER"), "step" not in c.tools, sc, c.calls)
    out = {"type": "result", "subtype": subtype, "is_error": subtype != "success", "num_turns": calls + 1, "result": sc.get("result", "played"),
           "modelUsage": {sc["model"]: {}} if sc.get("model") else {}}
    if sc.get("sid"):
        out["session_id"] = sc["sid"]
    if sc.get("cost") is not None:
        out["total_cost_usd"] = sc["cost"]
    print(json.dumps(out))
    return 1 if subtype != "success" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
