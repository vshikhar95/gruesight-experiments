import json

import build_recordings_dataset as dataset


def write(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    return target


def test_build_masks_filters_and_leaves_sources_alone(tmp_path):
    source = tmp_path / "runs"
    wall = write(source, "1-haiku/wall.jsonl", '{"command":"playtrace act /Users/someone/x","t":"/.claude/projects/-Users-someone-dev/a"}\n')
    write(source, "1-haiku/inputs.jsonl", '{"tick":0}\n')
    write(source, "1-haiku/requests.jsonl", "system prompt\n")
    write(source, "1-haiku/playtrace.db", "x")
    write(
        source,
        "1-haiku/claude-output.jsonl",
        '{"type":"system","subtype":"init","cwd":"/Users/someone"}\n'
        '{"type":"assistant","message":{"content":[{"type":"thinking","signature":"abc"}]}}\n',
    )
    write(source, "1-person/inputs.jsonl", '{"tick":0}\n')
    write(source, "games.jsonl", '{"player":"person"}\n{"player":"haiku"}\n')
    out = tmp_path / "out"

    manifest, problems = dataset.build([("game", source)], out)

    assert problems == []
    assert [entry["path"] for entry in manifest] == [
        "game/1-haiku/claude-output.jsonl",
        "game/1-haiku/inputs.jsonl",
        "game/1-haiku/wall.jsonl",
        "game/games.jsonl",
    ]
    assert "/Users/user/x" in (out / "game/1-haiku/wall.jsonl").read_text()
    assert "someone" not in (out / "game/1-haiku/wall.jsonl").read_text()
    assert "someone" in wall.read_text()
    events = (out / "game/1-haiku/claude-output.jsonl").read_text().splitlines()
    assert [json.loads(e) for e in events] == [
        {"type": "assistant", "message": {"content": [{"type": "thinking"}]}}
    ]
    assert (out / "game/games.jsonl").read_text() == '{"player":"haiku"}\n'


def test_owner_games_only_when_asked(tmp_path):
    source = tmp_path / "runs"
    write(source, "1-person-original/inputs.jsonl", "{}\n")
    assert dataset.build([("game", source)], tmp_path / "a")[0] == []
    assert len(dataset.build([("game", source)], tmp_path / "b", owner_games=True)[0]) == 1


def test_build_reports_what_it_cannot_make_safe(tmp_path):
    source = tmp_path / "runs"
    write(source, "1-a/rules.txt", "mail me@example.com about Secret Game\n")
    write(source, "1-a/log.jsonl", "sk-or-v1-0123456789abcdef\n")
    write(source, "1-a/inputs.jsonl", '{"path":"/Users/someone"}\n')
    write(source, "1-a/score.txt", "a map row ..@SS.SSRSSS\n")

    _, problems = dataset.build([("game", source)], tmp_path / "out", forbid=["secret game"])

    assert sorted(problems) == [
        "email left in game/1-a/rules.txt",
        "forbidden word left in game/1-a/rules.txt",
        "key left in game/1-a/log.jsonl",
        "masking would change game/1-a/inputs.jsonl",
    ]


def test_excluded_paths_are_left_out(tmp_path):
    source = tmp_path / "runs"
    write(source, "1-keep/inputs.jsonl", "{}\n")
    write(source, "1-drop/inputs.jsonl", "{}\n")
    manifest, _ = dataset.build([("game", source)], tmp_path / "out", exclude=["-drop/"])
    assert [entry["path"] for entry in manifest] == ["game/1-keep/inputs.jsonl"]
