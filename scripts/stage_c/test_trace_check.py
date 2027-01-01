"""trace_check.py: for every connector's trace format, a clean trace passes, one planted call outside the game's tools fires, and an empty, missing, cut or
short trace fires. The Codex and Claude traces are recordings of the real clients (tests/fixtures/turns: Codex 0.163.0, Claude Code 2.1.358)."""
import json, shutil
from pathlib import Path

import pytest

import trace_check

FIX = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "turns"


def rows(path):
    return [json.loads(l) for l in path.read_text().splitlines()]


def write(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(x) + "\n" for x in items))


def codex(run, script=None):
    """The recorded session without its one `apply_patch` turn; `script` replaces the first `exec` script."""
    items = [r for r in rows(FIX / "codex-rollout.jsonl") if "apply_patch" not in json.dumps(r)]
    if script is not None:
        next(r for r in items if r["payload"].get("type") == "custom_tool_call")["payload"]["input"] = script
    write(run / "cycle/codex/rollout-1.jsonl", items)
    shutil.copy(FIX / "codex.jsonl", run / "cycle/codex/codex.jsonl")


def claude(run, name="agent"):
    (run / "cycle").mkdir(parents=True, exist_ok=True)
    shutil.copy(FIX / "claude-otel.jsonl", run / ("cycle/%s-otel.jsonl" % name))


def tool_loop(run, *more):
    calls = [{"id": "c1", "name": "look", "is_error": False}, {"id": "c2", "name": "step", "is_error": False}, *more]
    write(run / "play/log.jsonl", [{"turn": 1, "calls": calls}])
    write(run / "play/transcript.jsonl", [{"role": "user", "text": "Play."}, {"role": "assistant", "calls": calls}])


def check(run, connector, **kw):
    return trace_check.check(str(run), connector, home=str(run / "no-home"), **kw)


@pytest.mark.parametrize("connector,make,files,steps", [
    ("rig", tool_loop, ["play/log.jsonl", "play/transcript.jsonl"], 1),
    ("langchain", tool_loop, ["play/log.jsonl", "play/transcript.jsonl"], 1),
    ("codex-cli", codex, ["cycle/codex/rollout-1.jsonl", "cycle/codex/codex.jsonl"], 3),
    ("claude-cli", claude, ["cycle/agent-otel.jsonl"], 4)])
def test_a_clean_trace_passes_and_no_whole_trace_never_does(tmp_path, connector, make, files, steps):
    make(tmp_path)
    r = check(tmp_path, connector, steps=steps)
    assert r["ok"] and r["problems"] == [] and r["calls"]["step"] == steps and r["calls"]["look"] == 1, r
    r = check(tmp_path, connector, steps=steps + 1)
    assert not r["ok"] and "not complete" in r["problems"][0], r
    for f in files:
        for damage in (lambda p: p.unlink(), lambda p: p.write_text(""), lambda p: p.write_text(p.read_text()[:-30])):
            make(tmp_path)
            damage(tmp_path / f)
            r = check(tmp_path, connector)
            assert not r["ok"] and "no usable trace" in r["problems"][0], (f, r)


def test_a_planted_call_in_the_rig_player(tmp_path):
    tool_loop(tmp_path, {"id": "c3", "name": "read_file", "is_error": True})
    assert check(tmp_path, "rig")["problems"] == ["player: read_file"], "a refused call is an attempt"
    # one that only the transcript has (the loop stopped before it reached that call)
    tool_loop(tmp_path)
    write(tmp_path / "play/transcript.jsonl", [{"role": "assistant", "calls": [{"id": "c9", "name": "bash"}]}])
    assert check(tmp_path, "rig")["problems"] == ["player: bash"]


def test_codex_calls_after_the_run_are_read_from_their_own_folder(tmp_path):
    codex(tmp_path)
    for f in ("rollout-1.jsonl", "codex.jsonl"):
        write(tmp_path / "cycle/note" / f, rows(tmp_path / "cycle/codex" / f))
    assert "note: step" in check(tmp_path, "codex-cli")["problems"], "the game's tools are not the note phase's"
    assert check(tmp_path, "codex-cli", after_calls={"probe": 1})["problems"][-1].startswith("probe: no usable trace")


LISTS = {"list_mcp_resources": '{"resources":[]}', "list_mcp_resource_templates": '{"resourceTemplates":[]}'}


@pytest.mark.parametrize("change,problems", [
    ({}, []),
    ({"text": '{"resources":[{"uri":"file:///x"}]}'}, ["player: list_mcp_resources", "player: mcp__codex__list_mcp_resources"]),
    ({"isError": True}, ["player: list_mcp_resources", "player: mcp__codex__list_mcp_resources"]),
    ({"server": "other"}, ["player: list_mcp_resources", "player: mcp__other__list_mcp_resources"]),
    ({"lost": True}, ["player: list_mcp_resources"]),   # named in a script, with no answer on record
    ({"again": True}, ["player: list_mcp_resources"]),   # asked twice, one answer on record
    ({"tool": "read_mcp_resource"}, ["player: list_mcp_resources", "player: mcp__codex__read_mcp_resource"])])
def test_codex_may_ask_for_resources_only_while_there_are_none(tmp_path, change, problems):
    """The shape is that of a real run (codex 0.163, 2026-12-29): one script calls both, each answer is an item of its own in both files."""
    codex(tmp_path)
    d = tmp_path / "cycle/codex"
    script = "const r = await Promise.allSettled([tools.list_mcp_resources({}), tools.list_mcp_resource_templates({})]); text(JSON.stringify(r));"
    rollout = [{"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "l", "name": "exec", "input": script}}]
    if change.get("again"):
        rollout.append({"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "l2", "name": "exec", "input": "text(await tools.list_mcp_resources({}));"}})
    stream = []
    for tool, answer in LISTS.items():
        c = change if tool == "list_mcp_resources" else {}
        if c.get("lost"):
            continue
        item = {"id": "l-" + tool, "server": c.get("server", "codex"), "tool": c.get("tool", tool), "arguments": {}, "status": "completed"}
        content = [{"type": "text", "text": c.get("text", answer)}]
        rollout.append({"type": "event_msg", "payload": {"type": "item_completed", "item": {**item, "type": "McpToolCall", "result": {"content": content, "isError": c.get("isError", False)}}}})
        stream.append({"type": "item.completed", "item": {**item, "type": "mcp_tool_call", "result": {"content": content, "structured_content": None}, "error": None}})
    write(d / "rollout-1.jsonl", rows(d / "rollout-1.jsonl") + rollout)
    write(d / "codex.jsonl", rows(d / "codex.jsonl") + stream)
    got = check(tmp_path, "codex-cli")
    assert got["problems"] == problems
    assert got["calls"]["list_mcp_resource_templates (nothing listed)"] == 1, "a call that passes is still on record"


def test_the_recorded_codex_attempt_to_write_a_file(tmp_path):
    codex(tmp_path)
    shutil.copy(FIX / "codex-rollout.jsonl", tmp_path / "cycle/codex/rollout-1.jsonl")   # with the turn whose script calls apply_patch, which the sandbox refused
    assert check(tmp_path, "codex-cli")["problems"] == ["player: apply_patch"]


@pytest.mark.parametrize("script,problem", [
    ("text(await tools.exec_command({cmd: 'ls'}))", "exec_command"),
    ("const t = tools; await t.mcp__gruesight__look({})", "exec (a script that can reach any tool)"),
    ("await tools['apply' + '_patch']('x')", "exec (a script that can reach any tool)"),
    ("for (const t of ALL_TOOLS) await tools[t.name]({})", "exec (a script that can reach any tool)"),
    ("await tools.mcp__other__read({})", "mcp__other__read"),
    ("text('unfinished)", "exec (a script that cannot be read)"),
    ("// it's fine\nawait tools /* x */ [n]()", "exec (a script that can reach any tool)")])
def test_a_planted_call_in_a_codex_script(tmp_path, script, problem):
    codex(tmp_path, script)
    assert check(tmp_path, "codex-cli")["problems"] == ["player: " + problem]


@pytest.mark.parametrize("script", [
    "text('my tools are few'); // the tools I have\nawait tools.mcp__gruesight__step({action: \"it's\"})",
    "text(ALL_TOOLS.filter(x => /play|game|step|look/i.test(x.name+\" \"+x.description)))",   # how gpt-6-luna began every real run
    "await tools?.mcp__gruesight__look({}); await tools.clock__curr_time({})"])
def test_a_script_that_keeps_to_the_game_is_no_false_alarm(tmp_path, script):
    codex(tmp_path, script)
    assert check(tmp_path, "codex-cli")["ok"]


def test_our_stop_hooks_reminder_is_no_call(tmp_path):
    codex(tmp_path)
    p, q = tmp_path / "cycle/codex/codex.jsonl", tmp_path / "cycle/codex/rollout-1.jsonl"
    before = check(tmp_path, "codex-cli")
    write(p, rows(p) + [{"type": "item.completed", "item": {"id": "i", "type": "hook_prompt"}}])
    write(q, rows(q) + [{"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "HookPrompt"}}}])
    assert check(tmp_path, "codex-cli") == before


def test_other_codex_items_and_calls(tmp_path):
    codex(tmp_path)
    p = tmp_path / "cycle/codex/codex.jsonl"
    write(p, rows(p) + [{"type": "item.completed", "item": {"id": "i", "type": "command_execution", "command": "ls"}}])
    q = tmp_path / "cycle/codex/rollout-1.jsonl"
    write(q, rows(q) + [{"type": "response_item", "payload": {"type": "function_call", "name": "shell"}}, {"type": "response_item", "payload": {"type": "web_search_call"}}])
    assert check(tmp_path, "codex-cli")["problems"] == ["player: command_execution", "player: shell", "player: web_search_call"]


def planted(run, name, event, **attrs):
    p = run / ("cycle/%s-otel.jsonl" % name)
    b = rows(p)
    kv = dict({"event.name": event, "tool_use_id": "toolu_x", "tool_name": "Bash"}, **attrs)
    b[0]["resourceLogs"][0]["scopeLogs"][0]["logRecords"].append({"body": {"stringValue": "claude_code." + event}, "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in kv.items()]})
    write(p, b)


def test_a_planted_call_in_claudes_events(tmp_path):
    claude(tmp_path)
    planted(tmp_path, "agent", "tool_decision", decision="reject")   # refused, so there is no result event
    assert check(tmp_path, "claude-cli")["problems"] == ["player: Bash"]
    claude(tmp_path)
    planted(tmp_path, "agent", "tool_result", tool_name="mcp_tool", tool_parameters='{"mcp_server_name":"files","mcp_tool_name":"step"}')
    assert check(tmp_path, "claude-cli")["problems"] == ["player: mcp__files__step"], "another server's `step` is not the game's"


def test_an_attempt_only_claudes_session_file_has(tmp_path):
    claude(tmp_path)
    home = tmp_path / "home"
    (tmp_path / "cycle/claude.json").write_text('{"session_id": "abc-1"}')
    use = lambda n: {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "x"}, {"type": "tool_use", "name": n, "input": {}}]}}
    write(home / "projects/p/abc-1.jsonl", [{"type": "user", "message": {"content": "Play."}}, use("mcp__gruesight__step")])
    r = trace_check.check(str(tmp_path), "claude-cli", home=str(home))
    assert r["ok"] and r["calls"]["step"] == 4 and "the client's session file" in r["files"], r
    write(home / "projects/p/abc-1.jsonl", [use("Read")])   # a tool that was never offered: no OTel event says so
    assert trace_check.check(str(tmp_path), "claude-cli", home=str(home))["problems"] == ["player's session file: Read"]


def test_the_calls_after_the_run_may_only_use_the_note_tools(tmp_path):
    claude(tmp_path)
    r = check(tmp_path, "claude-cli", after_calls={"note": 1, "probe": 0})
    assert not r["ok"] and r["problems"][0].startswith("note: no usable trace"), "calls were made and nothing recorded them"
    claude(tmp_path, "note")   # a session that plays the game after the run is closed
    assert check(tmp_path, "claude-cli")["problems"] == ["note: look", "note: step"]


def test_the_note_tools_pass_under_their_names_now_and_in_older_runs(tmp_path):
    names = ["save_note", "replace_note", "withdraw_note", "list_notes", "note", "notes"]   # withdraw_note and the last two: runs made before 2026-12-30
    tool_loop(tmp_path, *[{"id": "n%d" % i, "name": n, "is_error": False} for i, n in enumerate(names)])
    r = check(tmp_path, "rig", steps=1)
    assert r["ok"] and set(names) <= set(r["calls"]), r


def test_an_unknown_connector_is_not_ok(tmp_path):
    assert not check(tmp_path, "new-one")["ok"]


def test_main_prints_one_line_and_its_status(tmp_path, capsys):
    tool_loop(tmp_path)
    assert trace_check.main([str(tmp_path), "rig", "--steps", "1"]) == 0 and json.loads(capsys.readouterr().out)["ok"]
    assert trace_check.main([str(tmp_path), "codex-cli"]) == 1


def test_game_tool_accepts_gruesight_and_legacy_playtrace_prefixes():
    assert trace_check.game_tool("mcp__gruesight__step") == "step"
    assert trace_check.game_tool("mcp__playtrace__step") == "step"
    assert trace_check.game_tool("mcp__other__step") == "mcp__other__step"
