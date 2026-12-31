import json
import games as g

ev = lambda kind, **data: {"type": "event", "kind": kind, "data": data}


def test_outcome():
    start = ev("depth", place="Depth 1")
    assert g.outcome([start, ev("depth", place="Depth 2"), ev("death")]) == {"reached": True, "died": False}
    assert g.outcome([start, ev("death")]) == {"reached": False, "died": True}
    assert g.outcome([start]) == {"reached": False, "died": False}


def test_only_dungeons_played_both_ways_count(tmp_path, capsys):
    row = lambda seed, view, reached: dict(seed=seed, view=view, reached=reached, died=False, acts=1, ticks=1, requests=1, tool_errors=0, input_tokens=1, output_tokens=1, seconds=1)
    rows = [row(s, v, v == "text") for s in range(5) for v in g.VIEWS] + [row(9, "text", True)]
    g.games_file(tmp_path, "lost").write_text("".join(json.dumps(r | {"reached": False}) + "\n" for r in rows))
    g.report(tmp_path, "lost")
    assert "no verdict" in capsys.readouterr().out
    g.games_file(tmp_path, "m").write_text("".join(json.dumps(r) + "\n" for r in rows))
    g.report(tmp_path, "m")
    out = capsys.readouterr().out
    assert "5 dungeons" in out and "+100.0 points" in out and "PASS" in out
