"""run-child.sh end to end: the real LangChain loop against a scripted model server (fake_model.py) and a fake `gruesight` whose game closes after BUDGET steps.
Skipped without the player's environment: `make langchain` builds it, `make test-langchain` runs this file."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PY = HERE.parents[1] / ".venv-langchain" / "bin" / "python"
needs_langchain = pytest.mark.skipif(not PY.exists(), reason="no .venv-langchain (make langchain)")
FAKE = """#!%s
import json, os, sys, time
run, cmd, role = os.environ["GRUESIGHT_RUN"], sys.argv[1], os.environ.get("GRUESIGHT_ROLE")
if cmd == "prompt":
    print(json.dumps({"template_id": "t", "system": "SYSTEM", "user": "", "flags": sys.argv[2:]}))
elif cmd == "resume-prompt":
    left = int(open(run + "/resumes").read())
    if left: open(run + "/resumes", "w").write(str(left - 1)); print("Keep playing.")
elif cmd == "surface-fill":
    json.dump(sys.argv[2:], open(run + "/fill.json", "w"))
elif cmd == "mcp":
    json.dump({"argv": sys.argv, "env": dict(os.environ)}, open(run + "/mcp.json", "w"))
    steps, budget = 0, int(open(run + "/budget").read())
    schema = {"type": "object", "properties": {"action": {"type": "string"}}, "required": ["action"]}
    for line in sys.stdin:
        q = json.loads(line)
        if "id" not in q: continue
        if q["method"] == "initialize":
            r = {"protocolVersion": q["params"]["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "gruesight", "version": "1"}, "instructions": "RETRY RULE"}
        elif q["method"] == "tools/list" and role == "reflect":
            r = {"tools": [{"name": "save_note", "description": "Note", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]}
        elif q["method"] == "tools/call" and q["params"]["name"] == "save_note":
            r = {"content": [{"type": "text", "text": "noted abc"}], "_meta": {"gruesight/envelope": {"tool": "save_note", "ok": True, "closed": True}}}
        elif q["method"] == "tools/list":
            r = {"tools": [{"name": "step", "description": "Advance", "inputSchema": schema}, {"name": "look", "description": "Look", "inputSchema": {"type": "object", "properties": {}}}]}
        else:
            name, action = q["params"]["name"], q["params"]["arguments"].get("action", "")
            err = steps >= budget or action == "bad"
            if name == "step" and not err: steps += 1
            if action.startswith("slow"): time.sleep(0.3)
            env = {"tool": name, "ok": not err, "closed": steps >= budget, "error": {"code": "usage"} if err else None}
            r = {"content": [{"type": "text", "text": "%%s %%s: step %%d" %% (name, action, steps)}], "isError": err, "_meta": {"gruesight/envelope": env}}
        print(json.dumps({"jsonrpc": "2.0", "id": q["id"], "result": r}), flush=True)
""" % sys.executable
STEP = {"calls": [["step", {"action": "hold right 5"}]]}


def rows(path):
    return [json.loads(l) for l in path.read_text().splitlines()]


def launch(tmp_path, script, budget=3, turns=20, provider="local", model="m1", resumes=0, config="", key="", after=(), rc=0, prompt="Play.", **env):
    run = tmp_path / "run"
    (run / "cycle").mkdir(parents=True, exist_ok=True)
    for name, text in (("budget", str(budget)), ("resumes", str(resumes)), ("config.toml", config), ("run.id", "r1\n")):
        (run / name).write_text(text)
    fake = tmp_path / "gruesight"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    (tmp_path / "script.json").write_text(json.dumps(script))
    log = tmp_path / "requests.jsonl"
    log.unlink(missing_ok=True)
    server = subprocess.Popen([sys.executable, str(HERE / "fake_model.py"), str(tmp_path / "script.json"), str(log)], stdout=subprocess.PIPE, text=True)
    try:
        url = "http://127.0.0.1:%s/v1" % server.stdout.readline().strip()
        e = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GRUESIGHT_BIN": str(fake), "GRUESIGHT_RUN": str(run), "GRUESIGHT_MODEL": model, "GRUESIGHT_PROVIDER": provider, "GRUESIGHT_BASE_URL": url,
             "GRUESIGHT_MAX_COST_USD": "0.5", **env}
        p = subprocess.run(["bash", "-c", 'exec "$@" 7< <(printf %s "$0")', key, str(HERE / "run-child.sh"), str(turns), prompt, "--output-format", "json", *after], env=e, capture_output=True, text=True, timeout=120)
    finally:
        server.kill()
        server.wait()
    assert p.returncode == rc, p.stderr
    out = json.loads(p.stdout)
    out["stderr"] = (Path(env["GRUESIGHT_RECORD"]) / "play.err" if after or "RUN_MODE" in env else run / "cycle/play.err").read_text()
    return out, run, rows(log) if log.exists() else []


@needs_langchain
def test_a_run_to_the_budget_and_its_record(tmp_path):
    out, run, sent = launch(tmp_path, [{"text": "Looking.", "calls": [["look", {}]]}, STEP], GRUESIGHT_NOTEBOOK="/nb", GRUESIGHT_MEMORY_WRITE="off")
    assert (out["subtype"], out["stop_reason"], out["num_turns"], out["total_cost_usd"], out["is_error"]) == ("success", "run_closed", 4, 0, False), out
    assert out["modelUsage"] == {"m1": {"inputTokens": 40, "outputTokens": 8}}
    # what the model is sent: our two texts, the server's tools as they are, and nothing of LangChain's own
    body = sent[0]["body"]
    assert body["messages"] == [{"role": "system", "content": "SYSTEM\n\nRETRY RULE"}, {"role": "user", "content": "Play."}]
    assert [(t["function"]["name"], t["function"]["description"], "strict" in t["function"]) for t in body["tools"]] == [("step", "Advance", False), ("look", "Look", False)]
    assert body["tools"][0]["function"]["parameters"]["required"] == ["action"] and set(body) == {"model", "messages", "tools"} | ({"stream"} & set(body))
    assert "look : step 0" in json.dumps(sent[1]["body"]["messages"][-1]) and "SECRET" not in json.dumps(sent)
    log, tr = rows(run / "play/log.jsonl"), rows(run / "play/transcript.jsonl")
    assert [[c["name"] for c in l["calls"]] for l in log] == [["look"], ["step"], ["step"], ["step"]] and log[3]["calls"][0]["envelope"]["closed"] is True
    assert (log[0]["writer"], log[0]["model"], log[0]["usage"]) == ("langchain/1", "m1", {"input_tokens": 10, "output_tokens": 2})
    assert {l["reasoning"] for l in log} == {"SECRET THOUGHT"} and "SECRET" not in json.dumps(tr), "the log has what the provider returned; the transcript, which later calls are built from, does not"
    assert [m["role"] for m in tr] == ["system", "user"] + ["assistant", "tool"] * 4 and tr[2]["text"] == "Looking." and tr[3]["text"] == "look : step 0"
    seg = json.loads((run / "play/config.json").read_text())["segments"][0]
    assert seg["stop_reason"] == "run_closed" and seg["versions"]["langchain"] and seg["totals"]["acts"] == 3
    prompt = json.loads((run / "play/prompt.json").read_text())
    assert "--notebook-read" in prompt["flags"] and "--notebook-write" not in prompt["flags"] and prompt["user"] == "Play."


@needs_langchain
def test_calls_of_one_reply_run_one_at_a_time_in_order_and_stop_with_the_run(tmp_path):
    out, run, _ = launch(tmp_path, [{"calls": [["step", {"action": a}] for a in ("slow 1", "b", "slow 3", "d", "e")]}], budget=3)
    assert out["stop_reason"] == "run_closed" and out["num_turns"] == 1
    assert [m["text"] for m in rows(run / "play/transcript.jsonl") if m["role"] == "tool"] == ["step slow 1: step 1", "step b: step 2", "step slow 3: step 3"]
    assert len(rows(run / "play/log.jsonl")[0]["calls"]) == 3, "the calls after the end did not run"


@needs_langchain
def test_calls_that_cannot_run_are_answered_and_end_the_session_after_five(tmp_path):
    out, run, sent = launch(tmp_path, [{"calls": [["step", '{"action": ']]}, {"calls": [["shell", {}]]}, STEP, {"calls": [["step", '{"action'], ["step", {"action": "ok"}]]}, {"calls": [["step", {"action": "bad"}]]}], budget=9)
    assert (out["stop_reason"], out["num_turns"], out["subtype"]) == ("max_tool_errors", 9, "success"), out
    assert "not valid JSON" in sent[1]["body"]["messages"][-1]["content"] and "shell" in json.dumps(sent[2]["body"]["messages"][-1])
    log = rows(run / "play/log.jsonl")
    assert [(c["name"], c["is_error"]) for l in log[:4] for c in l["calls"]] == [("step", True), ("shell", True), ("step", False), ("step", True), ("step", False)]
    tr = [m for m in rows(run / "play/transcript.jsonl") if m["role"] == "assistant"]
    assert all([c["id"] for c in m["calls"]] == [c["id"] for c in l["calls"]] for m, l in zip(tr, log, strict=True)), "the reader of the turns pairs them by these ids"


@needs_langchain
def test_limits_and_resuming(tmp_path):
    out, _, _ = launch(tmp_path / "turns", [STEP], budget=50, turns=4)
    assert (out["subtype"], out["num_turns"], out["is_error"]) == ("error_max_turns", 4, False)
    out, run, sent = launch(tmp_path / "resume", [STEP, {"text": "Done."}], resumes=2)
    assert out["stop_reason"] == "model_done" and [r["body"]["messages"][-1]["content"] for r in sent[2:]] == ["Keep playing."] * 2
    assert json.loads((run / "play/config.json").read_text())["segments"][0]["resumes"] == 2
    assert launch(tmp_path / "none", [{"text": "Hello."}])[0]["stop_reason"] == "no_tool_calls"
    _, _, sent = launch(tmp_path / "history", [STEP], budget=5, config="[store]\nhistory_steps = 2\n")
    assert [len(r["body"]["messages"]) for r in sent] == [2, 4, 6, 6, 6]


@needs_langchain
def test_a_busy_provider_is_tried_again_and_a_refusal_is_not(tmp_path):
    out, run, sent = launch(tmp_path / "busy", [{"status": 429}, STEP], budget=1)
    assert out["stop_reason"] == "run_closed" and len(sent) == 2 and rows(run / "play/log.jsonl")[0]["retries"] == 1
    out, _, sent = launch(tmp_path / "refused", [{"status": 400}])
    assert (out["subtype"], out["is_error"], len(sent)) == ("error_during_execution", True, 1) and out["stop_reason"].startswith("error: OpenAIInvalidRequestError: Error code: 400") and "modelUsage" not in out


@needs_langchain
def test_the_money_and_the_key(tmp_path):
    paid = [{**STEP, "cost": 0.3}]
    out, run, sent = launch(tmp_path / "paid", paid, budget=9, provider="openrouter", model="x:free", key="not-a-real-key", GRUESIGHT_KEY_ENV="OPENROUTER_API_KEY", GRUESIGHT_KEY_FD="7")
    assert (out["stop_reason"], out["total_cost_usd"]) == ("max_cost", 0.6) and sent[0]["auth"] == "Bearer not-a-real-key" and sent[0]["body"]["usage"] == {"include": True}
    assert not any("not-a-real-key" in p.read_text() for p in run.rglob("*") if p.is_file()), "the key is in no file, nor in the server's environment"
    k = {"OPENROUTER_API_KEY": "k"}
    assert launch(tmp_path / "unknown", [STEP], provider="openrouter", model="x:free", **k)[0]["total_cost_usd"] is None, "a cost the provider did not report is unknown, not 0"
    out, _, sent = launch(tmp_path / "paidany", paid, budget=9, provider="openrouter", model="qwen/qwen3-coder", GRUESIGHT_ALLOW_PAID="1", **k)
    assert (out["stop_reason"], out["total_cost_usd"], len(sent)) == ("max_cost", 0.6, 2)
    out, _, sent = launch(tmp_path / "paidunknown", [STEP], budget=9, provider="openrouter", model="qwen/qwen3-coder", GRUESIGHT_ALLOW_PAID="1", **k)
    assert (out["stop_reason"], out["total_cost_usd"], len(sent)) == ("cost_unknown", None, 1), "a paid run stops immediately when cost is omitted"
    for name, model, env, why in (("nokey", "x:free", {}, "OPENROUTER_API_KEY is not set"), ("notfree", "x", k, "not a `:free` model"), ("nocap", "x", {**k, "GRUESIGHT_ALLOW_PAID": "1", "GRUESIGHT_MAX_COST_USD": "0"}, "--max-cost-usd")):
        out, _, sent = launch(tmp_path / name, paid, provider="openrouter", model=model, **env)
        assert out["is_error"] and out["total_cost_usd"] is None and sent == [] and why in out["stderr"], out
    # generic openai-chat with custom key over fd 7 works and fails closed on unknown cost
    out, _, sent = launch(tmp_path / "ds_paid", paid, budget=9, provider="openai-chat", model="deepseek-chat", key="ds-secret", GRUESIGHT_KEY_ENV="DEEPSEEK_API_KEY", GRUESIGHT_KEY_FD="7")
    assert (out["stop_reason"], out["total_cost_usd"]) == ("max_cost", 0.6) and sent[0]["auth"] == "Bearer ds-secret"
    out, _, sent = launch(tmp_path / "ds_unknown", [STEP], budget=9, provider="openai-chat", model="deepseek-chat", key="ds-secret", GRUESIGHT_KEY_ENV="DEEPSEEK_API_KEY", GRUESIGHT_KEY_FD="7")
    assert (out["stop_reason"], out["total_cost_usd"], len(sent)) == ("cost_unknown", None, 1)
    # openai-chat with GRUESIGHT_MAX_TOKENS works without usage.cost and stops cleanly at max_tokens
    out, _, sent = launch(tmp_path / "ds_tok", [STEP], budget=9, provider="openai-chat", model="deepseek-chat", key="ds-secret", GRUESIGHT_KEY_ENV="DEEPSEEK_API_KEY", GRUESIGHT_KEY_FD="7", GRUESIGHT_MAX_TOKENS="20")
    assert (out["stop_reason"], out["total_cost_usd"], out["cost_reported"], out["is_error"], len(sent)) == ("max_tokens", 0, False, False, 2)
    # a cost that is reported still counts under a token cap: the dollar cap stops the session
    out, _, sent = launch(tmp_path / "ds_priced", [{**STEP, "cost": 0.3}], budget=9, provider="openai-chat", model="deepseek-chat", key="ds-secret", GRUESIGHT_KEY_ENV="DEEPSEEK_API_KEY", GRUESIGHT_KEY_FD="7", GRUESIGHT_MAX_TOKENS="5000")
    assert (out["stop_reason"], out["total_cost_usd"], out["cost_reported"], len(sent)) == ("max_cost", 0.6, True, 2)
    # priced, unpriced, priced: the known sum is kept and capped, and is not called complete
    out, _, sent = launch(tmp_path / "ds_mixed", [{**STEP, "cost": 0.3}, STEP, {**STEP, "cost": 0.3}], budget=9, provider="openai-chat", model="deepseek-chat", key="ds-secret", GRUESIGHT_KEY_ENV="DEEPSEEK_API_KEY", GRUESIGHT_KEY_FD="7", GRUESIGHT_MAX_TOKENS="5000")
    assert (out["stop_reason"], out["total_cost_usd"], out["cost_reported"], len(sent)) == ("max_cost", 0.6, False, 3)
    # missing token usage fails closed even if the tool call closes the run on that turn
    out, _, sent = launch(tmp_path / "ds_tok_unknown", [{**STEP, "usage": None}], budget=1, provider="openai-chat", model="deepseek-chat", key="ds-secret", GRUESIGHT_KEY_ENV="DEEPSEEK_API_KEY", GRUESIGHT_KEY_FD="7", GRUESIGHT_MAX_TOKENS="20")
    assert (out["stop_reason"], out["subtype"], out["total_cost_usd"], out["is_error"], len(sent)) == ("run_closed", "error_during_execution", None, True, 1)

    # --allow-unknown-cost is refused before any request unless a token cap holds an openai-chat session
    for name, provider, cap in (("uc_nocap", "openai-chat", ()), ("uc_zero", "openai-chat", ("--max-tokens", "0")), ("uc_local", "local", ("--max-tokens", "20"))):
        run = tmp_path / "ds_tok" / "run"
        p = subprocess.run([os.environ.get("GRUESIGHT_LANGCHAIN_PYTHON", str(HERE.parents[1] / ".venv-langchain/bin/python")), "-I", str(HERE / "play.py"), "--provider", provider, "--model", "m", "--max-turns", "1",
                            "--max-cost-usd", "0.5", "--prompt", "Play.", "--allow-unknown-cost", *cap], env={"PATH": os.environ["PATH"], "GRUESIGHT_RUN": str(run), "GRUESIGHT_BIN": "/nonexistent"}, capture_output=True, text=True, timeout=120)
        assert p.returncode != 0 and p.stdout == "" and "--allow-unknown-cost is for --provider openai-chat" in p.stderr, (name, p.stderr)

@needs_langchain
def test_who_answered(tmp_path):
    assert set(launch(tmp_path / "other", [{**STEP, "model": "m2"}])[0]["modelUsage"]) == {"m2"}
    assert "modelUsage" not in launch(tmp_path / "silent", [{**STEP, "model": None}])[0], "the requested name is not proof of who answered"


@needs_langchain
def test_after_the_run_the_session_goes_on_or_a_fresh_question_is_asked(tmp_path):
    script = [{"text": "I try.", "calls": [["step", {"action": a}] for a in "abc"]}, {"when": "What did you learn", "text": "This.", "calls": [["save_note", {"text": "jump"}]]}, {"when": "noted abc", "text": "Done."},
              {"when": "One question", "text": "42"}]
    out, run, played = launch(tmp_path, script, budget=2)
    note = {"after": ("--resume", out["session_id"]), "GRUESIGHT_ROLE": "reflect", "GRUESIGHT_RECORD": str(run / "cycle/note"), "prompt": "What did you learn?"}
    got, _, sent = launch(tmp_path, script, turns=6, **note)
    assert (got["subtype"], got["num_turns"], got["session_id"], got["modelUsage"]["m1"]["inputTokens"]) == ("success", 2, out["session_id"], 20), "a note on the closed run does not end the call"
    body, m = sent[0]["body"], sent[0]["body"]["messages"]
    assert m[:3] == played[0]["body"]["messages"] + [m[2]] and [x["role"] for x in m] == ["system", "user", "assistant", "tool", "tool", "tool", "user"] and m[2]["content"] == "I try."
    assert "the session is over" in json.dumps(m[5]) and m[6]["content"] == "What did you learn?" and [t["function"]["name"] for t in body["tools"]] == ["save_note"]
    assert [[c["name"] for c in l["calls"]] for l in rows(run / "cycle/note/log.jsonl")] == [["save_note"], []] and len(rows(run / "play/log.jsonl")) == 1
    # a probe after the note method continues from where that ended, and asks a fresh question with no tools and nothing of the run
    _, _, sent = launch(tmp_path, script, **{**note, "GRUESIGHT_RECORD": str(run / "cycle/probe"), "prompt": "One question"})
    assert [x["role"] for x in sent[0]["body"]["messages"]][7:] == ["assistant", "tool", "assistant", "user"]
    got, _, sent = launch(tmp_path, script, prompt="One question", RUN_MODE="writer", GRUESIGHT_RECORD=str(run / "cycle/ask"))
    assert got["result"] == "42" and "session_id" not in got and sent[0]["body"]["messages"] == [{"role": "user", "content": "One question"}] and "tools" not in sent[0]["body"]
    got, _, sent = launch(tmp_path, script, rc=1, **{**note, "after": ("--resume", "langchain-other")})
    assert got["is_error"] and got["total_cost_usd"] is None and sent == [] and "not this run's session" in got["stderr"]


@needs_langchain
def test_a_resumed_total_is_cumulative_and_needs_kept_replies(tmp_path):
    k = {"OPENROUTER_API_KEY": "k", "provider": "openrouter", "model": "x:free"}
    out, run, _ = launch(tmp_path, [{**STEP, "cost": 0.1}], budget=2, **k)
    note = {"after": ("--resume", out["session_id"]), "GRUESIGHT_ROLE": "reflect", "GRUESIGHT_RECORD": str(run / "cycle/note")}
    assert (out["total_cost_usd"], launch(tmp_path, [{"text": "Nothing.", "cost": 0.1}], **note, **k)[0]["total_cost_usd"]) == (0.2, 0.3)
    # a fresh question into the same folder is no part of the session: not of its cost, not of its conversation
    ask = launch(tmp_path, [{"text": "FRESH", "cost": 0.1}], RUN_MODE="writer", GRUESIGHT_RECORD=str(run / "cycle/note"), prompt="Aside?", **k)[0]
    got, _, sent = launch(tmp_path, [{"text": "Nothing.", "cost": 0.1}], **note, **k)
    assert (ask["total_cost_usd"], got["total_cost_usd"]) == (0.1, 0.4) and not any(w in json.dumps(sent[0]["body"]) for w in ("FRESH", "Aside?"))
    # a run made until 2026-12-29 could be told not to keep the replies
    t = run / "play/transcript.jsonl"
    t.write_text("".join(json.dumps(m) + "\n" for m in rows(t) if m["role"] != "assistant"))
    assert "replies not kept" in launch(tmp_path, [STEP], rc=1, **{**note, "after": ("--resume", out["session_id"]), "GRUESIGHT_RECORD": str(run / "cycle/note")})[0]["stderr"]


def test_a_missing_environment_is_said_before_anything_runs(tmp_path):
    env = {"PATH": os.environ["PATH"], "GRUESIGHT_BIN": sys.executable, "GRUESIGHT_RUN": str(tmp_path), "GRUESIGHT_MODEL": "m", "GRUESIGHT_PROVIDER": "local", "GRUESIGHT_MAX_COST_USD": "1",
           "GRUESIGHT_LANGCHAIN_PYTHON": str(tmp_path / "none")}
    p = subprocess.run([str(HERE / "run-child.sh"), "1", "Play."], env=env, capture_output=True, text=True)
    assert p.returncode == 2 and "make langchain" in p.stderr and p.stdout == ""
