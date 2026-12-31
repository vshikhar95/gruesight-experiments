import argparse, json

import pytest

import dungeons as d


def ev(kind, tick, **data):
    return {"type": "event", "kind": kind, "tick": tick, "data": data}


def end(reason, tick):
    return {**ev("run_end", tick, reason=reason), "type": "core"}


@pytest.mark.parametrize("trace, want", [
    ([ev("depth", 0, place="Depth 1"), ev("depth", 90, place="Depth 4"), end("goal_reached", 90)], ("reached", 90)),
    ([ev("death", 40), end("lost", 40)], ("died", 40)),
    ([ev("depth", 50, place="Depth 4"), ev("death", 50)], ("died", 50)),  # both on one key: lost, as in the core
    ([ev("act", 599), end("tick_budget", 600)], ("out of keys", 600)),
    ([ev("act", 30), end("player_stuck", 30)], ("gave up", 30)),
    ([ev("act", 30)], ("unfinished", 30)),
    ([ev("depth", 700, place="Depth 4")], ("out of keys", 600)),  # a person who played on past the limit
])
def test_how_a_game_ended(trace, want):
    got = d.outcome(trace)
    assert (got["end"], got["keys"], got["reached"]) == (*want, want[0] == "reached")


def test_a_person_without_a_limit_and_a_run_that_contradicts_its_events():
    assert d.outcome([ev("depth", 700, place="Depth 4")], None)["end"] == "reached"
    with pytest.raises(ValueError):
        d.outcome([ev("act", 5), end("goal_reached", 5)])


def test_steps_carry_the_words_of_the_built_in_player_and_of_claude_code(tmp_path):
    write = lambda f, rows: (f.parent.mkdir(exist_ok=True), f.write_text("".join(json.dumps(r) + "\n" for r in rows)))
    keys = [{"buttons": ["up"], "frames": 2}, {"buttons": ["left"], "frames": 1}]
    a, b, e = tmp_path / "a", tmp_path / "b", tmp_path / "e"
    for run in (a, b, e):
        run.mkdir()
        write(run / "inputs.jsonl", keys)
    write(a / "play/log.jsonl", [{"calls": [{"id": "1", "name": "step", "envelope": {"tick_after": 3}}]}])
    write(a / "play/transcript.jsonl", [{"role": "assistant", "text": "to the door", "calls": [{"id": "1", "name": "step"}]}])
    write(b / "claude-output.jsonl", [{"message": {"content": [{"type": "text", "text": "to the door"}, {"type": "tool_use", "id": "1", "name": "mcp__playtrace__step"}]}},
                                      {"message": {"content": [{"type": "tool_result", "tool_use_id": "1", "content": [{"type": "text", "text": "tick 3\nmap"}]}]}}])
    assert d.steps(a) == d.steps(b) == [(0, 3, ["up", "up", "left"], "to the door")]
    assert d.steps(e) == [(0, 2, ["up", "up"], ""), (2, 3, ["left"], "")]  # no words: equal keys are one step


def test_a_later_try_is_shown_but_not_counted(tmp_path, capsys):
    rows = [{"player": "person", "seed": 500, "end": "reached", "reached": True, "keys": 326, "level": 4, "try": 3, "limit": None},
            {"player": "person", "seed": 1, "end": "died", "reached": False, "keys": 9, "level": 1, "try": 1, "limit": d.KEYS}]
    (tmp_path / "games.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    d.score(tmp_path)
    out = capsys.readouterr().out
    assert "| person | 1 | 0 | 1 |" in out and "reached at 326, level 4 (try 3, no limit: not counted above)" in out


def test_a_paid_model_needs_a_money_limit(tmp_path):
    a = argparse.Namespace(player="builtin", provider="openrouter", model="x/y", max_usd=None, max_game_usd=None, game=tmp_path, out=tmp_path)
    with pytest.raises(SystemExit):
        d.run_all(a)


def test_a_plan_players_price_is_in_the_table(tmp_path, capsys):
    row = {"player": "haiku", "seed": 1, "end": "died", "reached": False, "keys": 9, "level": 1, "plan_usd": 1.25}
    (tmp_path / "games.jsonl").write_text(json.dumps(row) + "\n")
    d.score(tmp_path)
    assert "| $1.25 (plan) |" in capsys.readouterr().out


def test_money_spent_on_a_broken_game_counts_after_a_restart(tmp_path, monkeypatch):
    played = []
    monkeypatch.setattr(d, "play", lambda a, seed: (played.append(seed), (None, 0.4))[1])
    a = argparse.Namespace(player="builtin", provider="openrouter", model="x/y", name=None, policy=None, max_usd=1.0, max_game_usd=0.5, game=tmp_path, out=tmp_path, workers=1, seeds=[1])
    for _ in range(3):
        d.run_all(a)
    assert played == [1, 1]  # 0.4 + 0.4 spent; a third try could pass the limit of 1.0


def test_seeds():
    assert d.seeds("500,502-504") == [500, 502, 503, 504]
