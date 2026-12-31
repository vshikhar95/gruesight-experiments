"""sdlpop_level_map: a synthetic 2305-byte level (no third-party data committed), plus one check on the real
levels 1 and 2 when a game checkout is present (SDLPOP_DIR, else ~/dev/personal/sdlpop; skipped otherwise)."""
import os
from pathlib import Path

import pytest

import sdlpop_level_map as m


def synthetic():
    """Rooms 1-2-3 in a row (3 has no link back to 2, 4 is cut off). Start room 1 with a level door (entry),
    room 3 has a level door (exit), a gate that starts open (mod 1) and one that starts shut (mod 2).
    Room 2 has an opener at tile 5 with doorlink 7 -> two targets: the exit door, then the shut gate."""
    fg, bg = bytearray(720), bytearray(720)
    dl1, dl2 = bytearray(256), bytearray(256)
    links = bytearray(96)

    def link(r, left=0, right=0, up=0, down=0):
        links[(r - 1) * 4:r * 4] = bytes([left, right, up, down])
    link(1, right=2)
    link(2, left=1, right=3)
    link(3, up=4)  # no reverse of 2->3, and 3->4 has no reverse either
    link(4)
    fg[0 * 30 + 12] = 16                      # entry door, room 1 row 1 col 2
    fg[2 * 30 + 13] = 16                      # exit door, room 3 row 1 col 3
    fg[2 * 30 + 4], bg[2 * 30 + 4] = 4, 1     # gate, room 3 row 0 col 4, starts open
    fg[2 * 30 + 9], bg[2 * 30 + 9] = 4, 2     # gate, room 3 row 0 col 9, starts closed
    fg[1 * 30 + 5], bg[1 * 30 + 5] = 15, 7    # opener, room 2 row 0 col 5, doorlink 7
    # doorlink 7: room 3, tile 13 (exit door), more follows; doorlink 8: room 3, tile 9, last (0x80)
    dl1[7], dl2[7] = (3 & 3) << 5 | 13, (3 >> 2) << 5 | 0
    dl1[8], dl2[8] = 0x80 | (3 & 3) << 5 | 9, (3 >> 2) << 5
    tail = bytes([1]) + bytes(24) + bytes(24) + bytes(15) + bytes([1, 10 * 1 + 2, 0xFF]) + bytes(2305 - 2048 - 1 - 63 - 3)
    d = bytes(fg) + bytes(bg) + bytes(dl1) + bytes(dl2) + bytes(links) + tail
    assert len(d) == 2305
    return d


def test_synthetic_level():
    L = m.parse_level(synthetic())
    a = m.analyze(L)
    assert a["start"] == {"room": 1, "row": 1, "col": 2, "dir": "left"}
    edges = {(e["from"], e["dir"], e["to"]): e["reverse_exists"] for e in a["edges"]}
    assert edges == {(1, "right", 2): True, (2, "left", 1): True, (2, "right", 3): False, (3, "up", 4): False}
    assert [(d["room"], d["row"], d["col"], d["role"]) for d in a["doors"]] == [(1, 1, 2, "entry"), (3, 1, 3, "exit")]
    assert [(g["col"], g["initial"]) for g in a["gates"]] == [(4, "open"), (9, "closed")]
    (b,) = a["buttons"]
    assert (b["kind"], b["room"], b["row"], b["col"], b["doorlink"]) == ("opener", 2, 0, 5, 7)
    assert [(t["room"], t["row"], t["col"], t["tile_name"]) for t in b["targets"]] == [(3, 1, 3, "level_door"), (3, 0, 9, "gate")]
    routes = {r["what"]: r["path"] for r in a["routes"]}
    assert routes["start -> exit door"] == [[1, "right"], [2, "right"], [3, None]]
    assert routes["start -> opener of exit door"] == [[1, "right"], [2, None]]
    assert routes["opener -> exit door"] == [[2, "right"], [3, None]]
    assert m.bfs(L, 1, 4)[-1] == [4, None] and m.bfs(L, 4, 1) is None
    assert "adjacency only" in a["note"]
    assert m.grid(L, 3)[0].startswith("....G") and m.grid(L, 3)[0].endswith("g")


def test_wrong_length_raises():
    with pytest.raises(ValueError):
        m.parse_level(bytes(2304))


def test_real_levels_1_and_2():
    game = Path(os.environ.get("SDLPOP_DIR", Path.home() / "dev" / "personal" / "sdlpop"))
    if not m.level_path(game, 2).exists():
        pytest.skip("no SDLPoP checkout")
    a = m.analyze(m.load_level(game, 2))
    assert a["start"]["room"] == 5
    assert [d["room"] for d in a["doors"] if d["role"] == "exit"] == [23]
    (opener,) = [b for b in a["buttons"] if b["room"] == 9 and b["kind"] == "opener"]
    assert any(t["room"] == 23 and t["tile"] == 16 for t in opener["targets"])
    assert next(r for r in a["routes"] if r["what"] == "start -> exit door")["path"][-1] == [23, None]
    assert m.analyze(m.load_level(game, 1))["start"]["room"] == 1
