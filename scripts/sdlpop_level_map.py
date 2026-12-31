#!/usr/bin/env python3
"""Offline map of SDLPoP levels: room graph, doors, gates, buttons, rough routes. Read-only, stdlib only.

  python3 -I scripts/sdlpop_level_map.py GAME_DIR_OR_LEVELS_DIR [LEVEL ...] [--text] [--rooms 4,5,10|all]

Level N is data/LEVELS/res(2000+N).bin, 2305 bytes (level_type, src/types.h). Default levels: 1 2.
Layout: fg[720] bg[720] doorlinks1[256] doorlinks2[256] roomlinks[24]{left,right,up,down} used_rooms
roomxs[24] roomys[24] fill[15] start_room start_pos start_dir. Rooms are 1-based, 0 = no neighbour;
tile i of room r is fg[(r-1)*30+i] & 0x1F, i = row*10+col; its modifier is bg at the same index.
"""
import argparse, json, sys
from collections import deque
from pathlib import Path

LEVEL_SIZE = 2305
DIRS = ("left", "right", "up", "down")
OPPOSITE = {"left": "right", "right": "left", "up": "down", "down": "up"}
NOTE = ("Room links are adjacency only. They do not prove a move is possible (walls, shut gates and drops "
        "are not in them), so a path length is a lower bound.")
TILE_NAMES = {1: "floor", 4: "gate", 6: "closer", 15: "opener", 16: "level_door", 17: "level_door_right"}
# tile type -> grid char; anything missing prints '?'
GRID = {0: ".", 1: "_", 2: "^", 3: "p", 5: "s", 6: "x", 7: "t", 8: "p", 9: "p", 10: "P", 11: "L", 12: "t",
        13: "m", 14: "d", 15: "x", 16: "E", 17: "E", 18: "C", 19: "T", 20: "#", 21: "k", 22: "S", 23: "b",
        24: "b", 25: "l", 26: "l", 27: "l", 28: "l", 29: "l", 30: "T"}
LEGEND = ("legend: _ floor  . empty  # wall  ^ spikes  L loose  g gate shut  G gate open  x button (opener/closer)  "
          "P potion  C chomper  E level door  p pillar  S sword  m mirror  k skeleton  T torch  t tapestry  "
          "d debris  s stuck button  b balcony  l lattice  ? other")


def level_path(path, n):
    p = Path(path)
    if (p / "data" / "LEVELS").is_dir():
        p = p / "data" / "LEVELS"
    return p / f"res{2000 + n}.bin"


def load_level(path, n):
    return parse_level(level_path(path, n).read_bytes())


def parse_level(d):
    if len(d) != LEVEL_SIZE:
        raise ValueError(f"level file is {len(d)} bytes, expected {LEVEL_SIZE}")
    o = 2048
    return {"fg": d[:720], "bg": d[720:1440], "dl1": d[1440:1696], "dl2": d[1696:1952],
            "links": [tuple(d[1952 + 4 * i:1956 + 4 * i]) for i in range(24)],
            "start_room": d[o + 1 + 24 + 24 + 15], "start_pos": d[o + 1 + 24 + 24 + 16],
            "start_dir": d[o + 1 + 24 + 24 + 17]}


def tile(L, room, pos):
    return L["fg"][(room - 1) * 30 + pos] & 0x1F


def where(room, pos):
    return {"room": room, "row": pos // 10, "col": pos % 10}


def trigger_chain(L, k):
    """Targets of a button with doorlink index k, as do_trigger_list walks them (src/seg007.c:656)."""
    out = []
    while True:
        d1, d2 = L["dl1"][k], L["dl2"][k]
        room, pos = ((d1 & 0x60) >> 5) + ((d2 & 0xE0) >> 3), d1 & 0x1F
        t = tile(L, room, pos) if 1 <= room <= 24 else None
        out.append({**where(room, pos), "tile": t, "tile_name": TILE_NAMES.get(t, str(t))})
        if d1 & 0x80 or k >= 255:
            return out
        k += 1


def bfs(L, src, dst):
    """Shortest room path as [[room, direction taken], ...], last entry's direction None; None if unreachable."""
    prev, q = {src: None}, deque([src])
    while q:
        r = q.popleft()
        if r == dst:
            break
        for d, n in zip(DIRS, L["links"][r - 1]):
            if n and n not in prev and n <= 24:
                prev[n] = (r, d)
                q.append(n)
    if dst not in prev:
        return None
    path, r, d = [], dst, None
    while r is not None:
        path.append([r, d])
        r, d = prev[r] if prev[r] else (None, None)
    return path[::-1]


def analyze(L):
    start = L["start_room"]
    edges = []
    for r in range(1, 25):
        for d, n in zip(DIRS, L["links"][r - 1]):
            if n:
                back = 1 <= n <= 24 and L["links"][n - 1][DIRS.index(OPPOSITE[d])] == r
                edges.append({"from": r, "dir": d, "to": n, "reverse_exists": back})
    doors, gates, buttons = [], [], []
    for i in range(720):
        t, room, pos = L["fg"][i] & 0x1F, i // 30 + 1, i % 30
        if t == 16:
            doors.append({**where(room, pos), "role": "entry" if room == start else "exit"})
        elif t == 4:
            gates.append({**where(room, pos), "modifier": L["bg"][i], "initial": "open" if L["bg"][i] == 1 else "closed"})
        elif t in (6, 15):
            buttons.append({**where(room, pos), "kind": "opener" if t == 15 else "closer", "doorlink": L["bg"][i],
                            "targets": trigger_chain(L, L["bg"][i])})
    exits = [d for d in doors if d["role"] == "exit"]
    routes = []
    for ex in exits:
        routes.append({"what": "start -> exit door", "to_room": ex["room"], "path": bfs(L, start, ex["room"])})
        for b in buttons:
            if b["kind"] == "opener" and any((t["room"], t["row"], t["col"]) == (ex["room"], ex["row"], ex["col"]) and t["tile"] == 16
                                               for t in b["targets"]):
                routes.append({"what": "start -> opener of exit door", "button": where(b["room"], b["row"] * 10 + b["col"]),
                               "path": bfs(L, start, b["room"])})
                routes.append({"what": "opener -> exit door", "button": where(b["room"], b["row"] * 10 + b["col"]),
                               "to_room": ex["room"], "path": bfs(L, b["room"], ex["room"])})
    row, col = divmod(L["start_pos"], 10)
    return {"start": {"room": start, "row": row, "col": col, "dir": "left" if L["start_dir"] == 255 else "right"},
            "edges": edges, "doors": doors,
            "exit_note": f"{len(exits)} exit doors (every level door outside the start room): all listed" if len(exits) > 1 else None,
            "gates": gates, "buttons": buttons, "routes": routes, "note": NOTE}


def grid(L, room):
    rows = []
    for row in range(3):
        s = ""
        for col in range(10):
            i = (room - 1) * 30 + row * 10 + col
            t = L["fg"][i] & 0x1F
            s += ("G" if L["bg"][i] == 1 else "g") if t == 4 else GRID.get(t, "?")
        rows.append(s)
    return rows


def fmt_path(p):
    return "unreachable by room links" if p is None else " ".join(f"{r}" + (f"-{d}->" if d else "") for r, d in p)


def text(n, L, a, rooms):
    s = a["start"]
    out = [f"== level {n}: start room {s['room']} row {s['row']} col {s['col']} facing {s['dir']}", NOTE]
    out.append("room links: " + "; ".join(f"{e['from']} {e['dir']}-> {e['to']}" + ("" if e["reverse_exists"] else " (NO reverse link)")
                                          for e in a["edges"]))
    out += [f"door: room {d['room']} row {d['row']} col {d['col']} {d['role']}" for d in a["doors"]]
    if a["exit_note"]:
        out.append(a["exit_note"])
    out += [f"gate: room {g['room']} row {g['row']} col {g['col']} starts {g['initial']} (modifier {g['modifier']})" for g in a["gates"]]
    for b in a["buttons"]:
        tg = ", ".join(f"room {t['room']} row {t['row']} col {t['col']} {t['tile_name']}" for t in b["targets"])
        out.append(f"{b['kind']}: room {b['room']} row {b['row']} col {b['col']} (doorlink {b['doorlink']}) -> {tg}")
    for r in a["routes"]:
        b = r.get("button")
        out.append(f"route {r['what']}" + (f" (button room {b['room']} row {b['row']} col {b['col']})" if b else "") + f": {fmt_path(r['path'])}")
    for room in rooms:
        out += [f"room {room}:"] + ["  " + row for row in grid(L, room)]
    out.append(LEGEND)
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("path", help="game dir or its data/LEVELS dir")
    ap.add_argument("levels", nargs="*", type=int, default=[1, 2])
    ap.add_argument("--text", action="store_true", help="readable summary instead of JSON")
    ap.add_argument("--rooms", default="", help="with --text: rooms to draw, e.g. 4,5,10 or all")
    a = ap.parse_args(argv)
    rooms = list(range(1, 25)) if a.rooms == "all" else [int(x) for x in a.rooms.split(",") if x]
    res = {}
    for n in a.levels or [1, 2]:
        L = load_level(a.path, n)
        res[n] = (L, analyze(L))
    if a.text:
        print("\n\n".join(text(n, L, an, rooms) for n, (L, an) in res.items()))
    else:
        print(json.dumps({str(n): an for n, (L, an) in res.items()}, indent=1))


if __name__ == "__main__":
    main()
