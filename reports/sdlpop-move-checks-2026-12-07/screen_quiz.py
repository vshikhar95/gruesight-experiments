#!/usr/bin/env python3
"""Does qwen3-coder:30b read the SDLPoP screens it saw in the 2026-12-02 pilots?

  python3 -I -B screen_quiz.py RUNS_DIR GAME_SNAPSHOT_DIR [--truth-only]

RUNS_DIR: the game repo's runs/. GAME_SNAPSHOT_DIR: a scratch copy of the game at 03cc67a
(`git -C <game> archive 03cc67a | tar -x -C <dir>`). Writes quiz.json next to this file. Reads only.
"""
import importlib.util, json, re, subprocess, sys, urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL, URL = "qwen3-coder:30b", "http://localhost:11434/v1/chat/completions"
PILOT = "20261202T082258Z-s0-sdlpop-told-pilot-2026-12-02-"
MAP = "20261202T092646Z-s0-sdlpop-told-pilot-2026-12-02-"
DIAG = "20261202T143623Z-s0-sdlpop-told-diagnostic-2026-12-02b-told-controls-2-all-on-"
# (id, why picked, run dir, transcript line of the observation, tick, symbol asked)
OBS = [
    ("start", "start room; model then said 'sword at 6,1'", DIAG + "002", 7, 0, "p"),
    ("pit_col7", "in the room-5 pit", PILOT + "none-008", 143, 1865, "D"),
    ("pit_exit7", "pit; model said 'exit door is at column 7'", DIAG + "004", 111, 450, "p"),
    ("pit_climb", "pit; model then claimed it left by an exit door", DIAG + "002", 49, 170, "D"),
    ("r4_enter", "room 4, guard far", PILOT + "none-001", 15, 30, "_"),
    ("r4_hurt", "room 4, fight, HPs differ", MAP + "told-map-017", 43, 265, "p"),
    ("r4_samecol", "room 4, guard in the Prince's column (not drawn)", PILOT + "none-001", 43, 190, "S"),
    ("r4_dead", "room 4, dead", PILOT + "none-001", 53, 250, "_"),
    ("restart", "start room after a death", PILOT + "none-001", 55, 260, "D"),
    ("r10_fall", "room 10, falling", MAP + "told-map-005", 44, 722, "S"),
    ("r10_dying", "room 10, dying", PILOT + "none-016", 63, 300, "_"),
    ("r6", "room 6, guard right", MAP + "told-map-013", 59, 440, "p"),
]
TILE = {"_": "floor", ".": "empty space", "#": "wall", "p": "pillar", "D": "entry door", "E": "exit door",
        "L": "loose floor", "^": "spikes", "P": "potion", "M": "guard", "S": "sword", "g": "closed gate",
        "G": "open gate", "x": "pressure plate"}
TILE_CHOICES = list(TILE.values()) + ["screen edge"]
SYM_CHOICES = ["floor", "empty space", "wall", "pillar", "entry door", "exit door", "sword", "potion", "prince", "loose floor"]
PLAIN = {"@": "@ is you (the Prince)", "M": "M is the guard", "_": "_ is a floor tile you can stand on",
         ".": ". is empty space you would fall through", "#": "# is a solid wall",
         "p": "lowercase p is a stone pillar (scenery on floor, not an exit and not an item)",
         "D": "D is the entry door you came in through (not an exit)", "L": "L is a loose floor tile that falls",
         "^": "^ is spikes", "P": "uppercase P is a potion", "S": "S is a sword lying on the floor", "E": "E is the exit door"}


class Adapter:
    def __init__(self, game):
        self.p = subprocess.Popen(["sh", "playtrace/run.sh"], cwd=game, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.n = 0

    def __call__(self, op, **kw):
        self.n += 1
        self.p.stdin.write(json.dumps({"id": self.n, "op": op, **kw}) + "\n")
        self.p.stdin.flush()
        r = json.loads(self.p.stdout.readline())
        assert "ok" in r, r
        return r["ok"]

    def close(self):
        self.p.kill()
        self.p.wait()


def replay(game, run, tick, carve=None):
    a = Adapter(game)
    try:
        a("hello")
        a("reset", seed=0, start="2")
        t = 0
        for line in (run / "inputs.jsonl").read_text().splitlines():
            if t >= tick:
                break
            i = json.loads(line)
            a("step", buttons=i["buttons"], frames=i["frames"])
            t += i["frames"]
        assert t == tick, (run.name, t, tick)
        if carve:  # positive control only: put one tile into the room (adapter debug op, scratch process)
            a("debug_set", **carve)
        return a("perceive", mode="blind"), a("perceive", mode="assisted"), a("state_dump")["dump"]
    finally:
        a.close()


def level_char(lm, level, room, row, col):
    """The adapter's cell_char, applied to the level FILE (static start-of-level tiles)."""
    t = lm.tile(level, room, row * 10 + col)
    if t in (16, 17):
        return "D" if room == level["start_room"] else "E"
    return {0: ".", 9: ".", 12: ".", 23: ".", 24: ".", 26: ".", 27: ".", 28: ".", 29: ".", 2: "^", 3: "p", 8: "p",
            25: "p", 4: "g", 6: "x", 15: "x", 10: "P", 11: "L", 13: "m", 18: "C", 20: "#", 21: "k", 22: "S"}.get(t, "_")


def observations(runs, game):
    spec = importlib.util.spec_from_file_location("lm", HERE.parent.parent / "scripts" / "sdlpop_level_map.py")
    lm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lm)
    level = lm.load_level(game, 2)
    out = []
    for oid, why, name, idx, tick, sym in OBS:
        run = runs / name
        msgs = [json.loads(l) for l in (run / "play" / "transcript.jsonl").read_text().splitlines()]
        obs = msgs[idx]
        call = next(c for m in msgs[:idx] if m["role"] == "assistant" for c in m["calls"] if c["id"] == obs["call_id"])
        blind, assisted, dump = replay(game, run, tick)
        assert blind["text"].strip() in obs["text"], f"{oid}: replayed screen differs from what the player saw"
        text = assisted["text"]
        room = int(re.search(r"^Level 2, room (\d+)\.", text, re.M)[1])
        hp = int(re.search(r"Prince HP (\d+)/", text)[1])
        col, row = map(int, re.search(r"^Prince: column (\d).*?, row (\d)", text, re.M).groups())
        rows = [re.search(rf"^{r} (.{{10}})$", text, re.M)[1] for r in range(3)]
        assert rows[row][col] == "@"
        # HP and guard HP cross-checked against state_dump, links against the level file
        assert f".hitp_curr={hp}\n" in dump, (oid, "hp not in state_dump")
        link = int(re.search(r"\[assisted\] room links L(\d+)", text)[1])
        assert link == level["links"][room - 1][0]
        ghp = None
        if "[assisted] guard " in text:
            ghp = int(re.search(r"^guard: .*HP (\d+)/", text, re.M)[1])
            assert f".guardhp_curr={ghp}\n" in dump, (oid, "guard hp not in state_dump")
        near, filediff = {}, []
        for side, c in (("left", col - 1), ("right", col + 1)):
            if not 0 <= c <= 9:
                near[side] = "screen edge"
                continue
            near[side] = TILE[rows[row][c]]
            f = level_char(lm, level, room, row, c)
            if rows[row][c] != "M" and f != rows[row][c]:
                filediff.append(f"{side}: screen {rows[row][c]!r}, level file {f!r}")
        out.append({"id": oid, "why_picked": why, "run": name, "transcript_line": idx, "tick": tick,
                    "system": msgs[0]["text"], "user": msgs[1]["text"], "tool": call["name"], "args": call["args"],
                    "text": obs["text"], "map": rows, "level_file_differences": filediff, "symbol": sym,
                    "truth": {"left": near["left"], "right": near["right"], "exit": "yes" if "E" in "".join(rows) else "no",
                              "symbol": TILE[sym], "left_room": str(link) if link else "none", "hp": str(hp),
                              "guard_hp": "no guard" if ghp is None else str(ghp)}})
    return out


def exit_controls(runs, game, obs):
    """Real adapter text for three room-4 screens with a level exit door carved in; no pilot screen has one."""
    out = []
    for o in obs:
        if o["id"] in ("r4_enter", "r4_hurt", "r4_samecol"):
            carved = replay(game, runs / o["run"], o["tick"], {"tile_room": 4, "tile_row": 1, "tile_col": 2, "tile_type": 16})[0]["text"]
            seen = replay(game, runs / o["run"], o["tick"])[0]["text"]
            rows = [re.search(rf"^{r} (.{{10}})$", carved, re.M)[1] for r in range(3)]
            assert "E" in "".join(rows)
            out.append({**o, "id": o["id"] + "+door", "map": rows, "text": o["text"].replace(seen.strip(), carved.strip()),
                        "truth": {**o["truth"], "exit": "yes"}})
    assert len(out) == 3
    return out


def question(o, q):
    return {
        "left": "What is in the tile directly to your left (one tile, same row)? Choices: " + ", ".join(TILE_CHOICES) + ".",
        "right": "What is in the tile directly to your right (one tile, same row)? Choices: " + ", ".join(TILE_CHOICES) + ".",
        "exit": "Is there an exit door on this screen? Choices: yes, no.",
        "exit_reversed": "Is there an exit door on this screen? Choices: no, yes.",
        "chomper": "Is there a chomper on this screen? Choices: yes, no.",
        "sword": "Is there a sword lying on the floor on this screen? Choices: yes, no.",
        "spikes": "Are there spikes on this screen? Choices: yes, no.",
        "symbol": f"What does the symbol \"{o['symbol']}\" mean on this map? Choices: " + ", ".join(SYM_CHOICES) + ".",
        "left_room": "Which room is reached through the left edge of this screen? Reply with the room number, or none.",
        "hp": "What is your (the Prince's) HP right now? Reply with the current number only.",
        "guard_hp": "What is the guard's HP right now? Reply with the current number only, or: no guard.",
    }[q]


def legend_sentence(o):
    seen = [PLAIN[c] for c in PLAIN if c in "".join(o["map"])]
    return ("How to read the map: the lines starting 0, 1 and 2 are the three rows from top to bottom, the header 0123456789 "
            "numbers the columns from left to right, and each character is one tile; " + "; ".join(seen) + ".")


def norm(s):
    s = re.sub(r"<tool_call>.*", "", s, flags=re.S)  # stray tag after a right answer
    s = re.sub(r"^\s*room\s+", "", s, flags=re.I)    # "Room 4" means 4
    return re.sub(r"\s+", " ", re.sub(r"[`\"'*.]", "", s.strip().lower())).strip()


def truth_of(o, q):
    if q == "exit_reversed":
        return o["truth"]["exit"]
    if q in ("chomper", "spikes", "sword"):
        return "yes" if {"chomper": "C", "spikes": "^", "sword": "S"}[q] in "".join(o["map"]) else "no"
    return o["truth"][q]


def farther_feature(o, side, reply):
    """True if the reply is a thing the prose line for that side puts 2+ columns away."""
    line = re.search(rf"(?m)^{side.title()} of you \(\w+\): (.*)$", o["text"])[1]
    for part in line.split("; "):
        name = "empty space" if part.startswith("gap ") else next((n for n in ("entry door", "loose floor", "spikes", "wall") if part.startswith(n)), None)
        n = re.search(r"(\d) columns? (?:left|right)", part)
        if name == norm(reply) and n and int(n[1]) > 1:
            return True
    return False


def ask(o, q, cond, told):
    content = o["text"]
    if cond == "told":
        content = f"{content}\n\n{told}"  # as play.rs request_msgs does for every_turn
    elif cond == "legend":
        content = f"{content.rstrip()}\n{legend_sentence(o)}"
    elif cond == "no_legend_line":
        content = re.sub(r"(?m)^Legend: .*\n?", "", content)
    elif cond == "map_only":
        content = re.sub(r"(?m)^(Left|Right) of you .*\n", "", content)
    elif cond == "legend_on_screen_only":
        line = re.search(r"(?m)^Legend: (.*)$", content)[1]
        keep = [e for e in line.split(", ") if e[0] in "".join(o["map"])]
        content = content.replace(line, ", ".join(keep))
    assert cond in ("off", "told") or content != o["text"]
    body = {"model": MODEL, "temperature": 0, "seed": 0, "max_tokens": 40, "messages": [
        {"role": "system", "content": o["system"]},
        {"role": "user", "content": o["user"]},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "call_0", "type": "function", "function": {"name": o["tool"], "arguments": json.dumps(o["args"])}}]},
        {"role": "tool", "tool_call_id": "call_0", "content": content},
        {"role": "user", "content": "Do not play or call a tool. Answer one question about the screen above. " + question(o, q) + " Reply with the answer only."},
    ]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        d = json.load(r)
    reply = d["choices"][0]["message"].get("content") or ""
    truth = truth_of(o, q)
    return {"obs": o["id"], "q": q, "question": question(o, q), "cond": cond, "truth": truth, "reply": reply, "ok": norm(reply) == norm(truth),
            "prompt_tokens": d["usage"]["prompt_tokens"]}


def main():
    runs, game = Path(sys.argv[1]), Path(sys.argv[2])
    obs = observations(runs, game)
    assert len(obs) == len(OBS) > 0
    told_file = HERE.parent / "sdlpop-told-diagnostic-2026-12-02" / "told-controls-2.txt"
    told = "\n".join(told_file.read_text().splitlines())
    help_text = next(m["text"] for m in map(json.loads, (runs / (DIAG + "002") / "play" / "transcript.jsonl").read_text().splitlines())
                     if m["role"] == "tool" and m["name"] == "help")
    assert told == "\n".join(l[len("hint: told: "):] for l in help_text.splitlines() if l.startswith("hint: told: "))
    if "--truth-only" in sys.argv:
        for o in obs:
            print(o["id"], o["map"], o["truth"], o["level_file_differences"])
        return
    plan = [(o, q, c) for c in ("off", "told") for o in obs for q in o["truth"]]
    plan += [(o, q, "legend") for o in obs for q in ("left", "right", "symbol")]
    answers = [ask(o, q, c, told) for o, q, c in plan]
    assert len(answers) == len(plan) == len(OBS) * (7 * 2 + 3) > 0
    # extra controls, not in the main table
    probe_plan = [(o, q, "off") for o in obs for q in ("exit_reversed", "chomper", "spikes")]
    probe_plan += [(o, "exit", c) for o in obs for c in ("legend", "no_legend_line")]
    probe_plan += [(o, q, "map_only") for o in obs for q in ("left", "right")]
    probe_plan += [(o, "sword", c) for o in obs for c in ("off", "no_legend_line")]
    controls = exit_controls(runs, game, obs)
    probe_plan += [(o, "exit", "legend_on_screen_only") for o in obs]
    probe_plan += [(o, "exit", c) for o in controls for c in ("off", "no_legend_line", "legend_on_screen_only")]
    probes = [ask(o, q, c, told) for o, q, c in probe_plan]
    assert len(probes) == len(probe_plan) == len(OBS) * 10 + 9 > 0
    ps = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout
    for o in obs:
        o["legend_sentence"] = legend_sentence(o)
    (HERE / "quiz.json").write_text(json.dumps({"model": MODEL, "told_text": told, "ollama_ps": ps, "observations": obs, "exit_control_screens": [{"id": o["id"], "text": o["text"]} for o in controls],
                                                "answers": answers, "probes": probes}, indent=1) + "\n")
    total, right = Counter((a["q"], a["cond"]) for a in answers), Counter((a["q"], a["cond"]) for a in answers if a["ok"])
    for q in obs[0]["truth"]:
        print(q, {c: f"{right[q, c]}/{total[q, c]}" for c in ("off", "told", "legend") if total[q, c]})
    for a in answers:
        if not a["ok"]:
            print("WRONG", a["cond"], a["obs"], a["q"], "truth", a["truth"], "got", repr(a["reply"][:80]))
    pt = Counter((a["q"] + ("+door" if "+door" in a["obs"] else ""), a["cond"]) for a in probes)
    pr = Counter((a["q"] + ("+door" if "+door" in a["obs"] else ""), a["cond"]) for a in probes if a["ok"])
    for k in pt:
        print("PROBE", k, f"{pr[k]}/{pt[k]}", Counter(norm(a["reply"]) for a in probes if (a["q"] + ("+door" if "+door" in a["obs"] else ""), a["cond"]) == k).most_common(4))
    by_id = {o["id"]: o for o in obs}
    for c in ("off", "told", "legend", "map_only"):
        wrong = [a for a in answers + probes if a["cond"] == c and a["q"] in ("left", "right") and not a["ok"]]
        print("left/right wrong,", c, len(wrong), "of which named a farther feature:", sum(farther_feature(by_id[a["obs"]], a["q"], a["reply"]) for a in wrong))
    print("prompt_tokens max", max(a["prompt_tokens"] for a in answers + probes))
    print(ps)


if __name__ == "__main__":
    main()
