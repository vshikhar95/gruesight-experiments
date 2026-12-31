#!/usr/bin/env python3
"""Search SDLPoP level 2 moves using only what `hold` / `wait` can say, and write fixtures.json.

Drives the playtrace adapter directly (one process per candidate, replay from reset). No debug_set.
Usage: python3 search.py [GAME_DIR]    (about 3 minutes on 10 cores)
Expectations written here come from the direct driver; check_moves.py re-checks them through the CLI.
"""
import json, os, random, re, subprocess, sys, tempfile, time
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else next(
    p / "sdlpop" for p in HERE.parents if (p / "sdlpop/playtrace.toml").exists())
TICK0 = "ea11ddaeeb9c3a3b"
ENTRIES = ["hold left 33", "hold left 16; hold left up 6"]  # run into room 4 / running jump into room 4


def parse(line):
    return [([] if w[0] == "wait" else w[1:-1], int(w[-1])) for w in (s.split() for s in line.split(";")) if w]


def text_of(inputs):
    return "; ".join(f"hold {' '.join(b)} {n}" if b else f"wait {n}" for b, n in inputs)


class Sim:
    def __init__(self, game):
        self.p = subprocess.Popen(["sh", "playtrace/run.sh"], cwd=game, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.events = []
        self.rq(op="hello")
        self.rq(op="reset", seed=0, start="2")

    def rq(self, **k):
        self.p.stdin.write(json.dumps(dict(id=1, **k)) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())["ok"]

    def do(self, line):
        for buttons, n in parse(line):
            self.events += self.rq(op="step", buttons=buttons, frames=n)["events"]

    def state(self):
        t = self.rq(op="perceive", mode="assisted")["text"]  # assisted: used by the search only
        room, hp = map(int, re.search(r"room (\d+)\. .*HP (\d+)/", t).groups())
        col, row, pose = re.search(r"column (\d+) .*row (\d+) .*facing \w+, ([^,.]+)", t).groups()
        x, frame, sword, alive, tick = map(int, re.search(
            r"\[assisted\] x=(\d+) y=\d+ frame=(\d+) .*sword=(\d+) alive=(-?\d+).*tick=(\d+)", t).groups())
        g = re.search(r"\n\w[\w ]*: (?:(\d+) columns? \w+|same column).*HP (\d+)/", t)
        gx = re.search(r"guard x=(\d+) y=\d+ frame=(\d+)", t)
        return dict(room=room, col=int(col), row=int(row), pose=pose, hp=hp, x=x, frame=frame, sword=sword,
                    alive=alive, tick=tick, guard_hp=int(g[2]) if g else None,
                    guard_cols=int(g[1] or 0) if g else None,
                    gx=int(gx[1]) if gx else None, gframe=int(gx[2]) if gx else None,
                    loose_intact=bool(re.search(r"\n1 .{7}LL", t)))

    def close(self):
        self.p.kill()
        self.p.wait()


def run(line):
    s = Sim(GAME)
    s.do(line)
    d = s.state()
    d["hash"] = s.rq(op="state_hash")["hash"]
    d["guard_hit"] = [e["data"]["hp"] for e in s.events if e["kind"] == "guard_hp_change"]
    s.close()
    return d


def alive(d):
    return d["alive"] < 0 and d["hp"] > 0


GOALS = {
    "leave_start_room_left": ("in room 4, upper floor, HP 3",
                              lambda d: alive(d) and (d["room"], d["row"], d["hp"]) == (4, 1, 3)),
    "pit_escape": ("back on the upper floor of room 5, HP 3",
                   lambda d: alive(d) and (d["room"], d["row"], d["hp"]) == (5, 1, 3)),
    "pit_escape_shift": ("back on the upper floor of room 5, HP 3",
                         lambda d: alive(d) and (d["room"], d["row"], d["hp"]) == (5, 1, 3)),
    "running_jump_loose_floor": ("room 4, upper floor, HP 3, both loose tiles still there",
                                 lambda d: alive(d) and (d["room"], d["row"], d["hp"]) == (4, 1, 3) and d["loose_intact"]),
    "strike_guard": ("guard lost HP, Prince alive", lambda d: alive(d) and min(d["guard_hit"], default=3) < 3),
    "kill_guard": ("guard dead, Prince alive", lambda d: alive(d) and 0 in d["guard_hit"]),
    "kill_guard_forgiving": ("guard dead, Prince alive", lambda d: alive(d) and 0 in d["guard_hit"]),
    "kill_guard_rhythm": ("guard dead, Prince alive", lambda d: alive(d) and 0 in d["guard_hit"]),
    "reach_room_6": ("standing in room 6, upper floor",
                     lambda d: alive(d) and (d["room"], d["row"]) == (6, 1)),
}


def perturbations(line):
    inputs = parse(line)
    for i, (b, n) in enumerate(inputs):
        for delta in (-2, -1, 1, 2):
            if n + delta >= 1:
                yield text_of(inputs[:i] + [(b, n + delta)] + inputs[i + 1:])


def tolerance(pool, name, line):
    goal_text, goal = GOALS[name]
    res = pool.map(run, list(perturbations(line)))
    return dict(goal=goal_text, kept=sum(map(goal, res)), tried=len(res))


def controller(a):
    """Frame-by-frame fighter that reads hidden state (pixel positions, animation frames)."""
    entry, reach, parry_at, patience = a
    s = Sim(GAME)
    s.do(entry)
    log, pressed = [], False
    for i in range(500):
        d = s.state()
        if d["guard_hp"] in (0, None) or d["hp"] == 0 or d["room"] != 4:
            break
        b, dist = [], d["x"] - d["gx"]
        if d["sword"] == 2 and not pressed:
            if d["gframe"] in parry_at and dist <= reach + 8:
                b = ["up"]
            elif d["frame"] in (158, 170, 171, 150, 161, 167):  # Prince can act
                if dist > reach:
                    b = ["left"]
                elif i >= patience or d["frame"] in (150, 161, 167):
                    b = ["shift"]
        pressed = bool(b)
        s.do(text_of([(b, 1)]))
        if log and log[-1][0] == b:
            log[-1] = (b, log[-1][1] + 1)
        else:
            log.append((b, 1))
    d = s.state()
    s.close()
    return d["guard_hp"] == 0 and d["hp"] > 0, d["hp"], f"{entry}; {text_of(log)}; wait 20"


def column_player(seed):
    """Random fighter that sees only what blind `look` shows (columns to the guard). seed < 0: fixed rhythm."""
    r = random.Random(seed)
    s = Sim(GAME)
    used = [r.choice(ENTRIES), f"wait {r.randrange(1, 40)}"]
    s.do("; ".join(used))
    press = r.choice([1, 2, 4, 8])  # how long every button press is held
    near = r.choice([0, 1, 2, 3])
    far = f"hold left {press}; wait {r.randrange(1, 14)}"
    a, b = r.randrange(1, 14), r.randrange(1, 9)
    hit, parry = f"hold shift {press}; wait {a}", f"hold up {press}; wait {b}"
    close = r.choice([hit, f"{parry}; {hit}", f"{hit}; {parry}", f"hold left {press}; wait {b}; {hit}"])
    advances = r.randrange(0, 6)
    for i in range(60):
        d = s.state()
        # the guard line vanishes one tick after he dies, so kills are read from events, not from this line
        if d["guard_hp"] in (0, None) or d["hp"] == 0 or d["room"] != 4:
            break
        looks = seed >= 0
        used.append(far if (looks and d["guard_cols"] > near) or (not looks and i < advances) else close)
        s.do(used[-1])
    used.append("wait 20")
    s.do(used[-1])
    d = s.state()
    hps = [e["data"]["hp"] for e in s.events if e["kind"] == "guard_hp_change"]
    s.close()
    return dict(kill=alive(d) and 0 in hps, hit=min(hps, default=3) < 3, hp=d["hp"], press=press, used=used,
                pattern=" + ".join(w.split()[1] for w in close.split(";") if w.split()[0] == "hold"))


def main():
    t0 = time.time()
    s = Sim(GAME)
    got = s.rq(op="state_hash")["hash"]
    s.close()
    assert got == TICK0, f"tick-0 hash {got} != {TICK0}"
    found = {}
    with Pool(10) as pool:
        # what plain "hold left N" does
        res = pool.map(run, [f"hold left {n}; wait 40" for n in range(1, 41)])
        for n, d in enumerate(res, 1):
            print(f"hold left {n}: room {d['room']} col {d['col']} row {d['row']} hp {d['hp']}")

        found["leave_start_room_left"] = ["hold left 33", "wait 8"]
        found["pit_escape"] = ["hold right 30; wait 30", "hold left 1; wait 20", "hold up 20; wait 20"]
        # the way the hint and told text describe it, in short steps: hang with shift, then climb
        found["pit_escape_shift"] = ["hold right 30; wait 30", "hold left 1; wait 20", "hold shift up 8",
                                     "hold shift 12", "hold shift up 8", "wait 30"]
        for n, d in zip((8, 12, 16, 20, 30), pool.map(run, [
                f"hold right 30; wait 30; hold up {n}; wait 40" for n in (8, 12, 16, 20, 30)])):
            print(f"pit, no turn, hold up {n}: row {d['row']}")
        ups = range(6, 31)
        res = pool.map(run, [f"hold right 30; wait 30; hold left 1; wait 20; hold up {n}; wait 40" for n in ups])
        print("pit: turn left then hold up N works for N =", [n for n, d in zip(ups, res) if d["row"] == 1])

        runs = range(10, 41)
        res = pool.map(run, [f"hold left {a}; hold left up 6; wait 30" for a in runs])
        print("jump: run-up ticks that clear both loose tiles =",
              [a for a, d in zip(runs, res) if GOALS["running_jump_loose_floor"][1](d)])
        found["running_jump_loose_floor"] = ["hold left 16", "hold left up 6; wait 30"]

        # one strike: pick the most forgiving of a small grid
        grid = [(e, w, k) for e in ENTRIES for w in range(31, 41) for k in (8,)]
        lines = [f"{e}; wait {w}; hold shift 1; wait {k}" for e, w, k in grid]
        hits = [line for line, d in zip(lines, pool.map(run, lines)) if GOALS["strike_guard"][1](d)]
        print(f"strike: {len(hits)}/{len(lines)} single-strike candidates hit")
        best = max(hits, key=lambda x: (lambda t: t["kept"] / t["tried"])(tolerance(pool, "strike_guard", x)))
        e = next(e for e in ENTRIES if best.startswith(e))
        wait, strike = best[len(e) + 2:].split("; ", 1)
        found["strike_guard"] = [e, wait, strike]

        grid = [(e, reach, p, w) for e in ENTRIES for reach in range(14, 36, 2)
                for p in [(), (151,), (152,), (153,), (168,), (151, 152), (152, 153)] for w in [0, 30, 40, 50, 60]]
        res = pool.map(controller, grid)
        wins = list(dict.fromkeys((hp, line) for won, hp, line in res if won))
        print(f"controller (reads hidden state): {sum(r[0] for r in res)}/{len(grid)} settings kill the guard")
        wins = [(hp, line) for (hp, line), d in zip(wins, pool.map(run, [w[1] for w in wins]))
                if GOALS["kill_guard"][1](d)]
        short = min(wins, key=lambda w: (-w[0], len(parse(w[1]))))[1]
        tol = {line: tolerance(pool, "kill_guard", line) for _, line in wins[:20]}
        robust = max(tol, key=lambda x: tol[x]["kept"] / tol[x]["tried"])

        def lines_of(line):  # one `act` per button press, the way a player would send it
            return [x.strip("; ") for x in re.split(r"; (?=hold )", line)]

        found["kill_guard"] = lines_of(short)
        found["kill_guard_forgiving"] = lines_of(robust)

        for label, seeds in (("fixed rhythm, no looking", range(-1500, 0)),
                             ("looks, column distance only", range(0, 1500))):
            res = pool.map(column_player, seeds)
            print(f"{label}: {len(res)} players, kills {sum(p['kill'] for p in res)}, "
                  f"kills at full HP {sum(p['kill'] and p['hp'] == 3 for p in res)}, "
                  f"landed a hit {sum(p['hit'] for p in res)}, died {sum(p['hp'] == 0 for p in res)}")
            for press in (1, 2, 4, 8):
                group = [p for p in res if p["press"] == press]
                print(f"  presses held {press}: kills {sum(p['kill'] for p in group)}/{len(group)}")
            for pattern in sorted({p["pattern"] for p in res}):
                group = [p for p in res if p["pattern"] == pattern]
                print(f"  repeated close-range presses {pattern}: kills {sum(p['kill'] for p in group)}/{len(group)}")
            kills = [p for p in res if p["kill"]]
            if kills and label.startswith("fixed"):
                best = min(kills, key=lambda p: (-p["hp"], len(p["used"])))
                found["kill_guard_rhythm"] = best["used"]
                print("  simplest rhythm kill:", best["used"])

        ns = range(2, 61, 2)
        res = pool.map(run, [f"{short}; hold left {n}; wait 20" for n in ns])
        walk = [n for n, d in zip(ns, res) if GOALS["reach_room_6"][1](d)]
        print("room 6: walk ticks N that end standing there =",
              walk, "dead:", [n for n, d in zip(ns, res) if d["hp"] == 0])
        found["reach_room_6"] = found["kill_guard"] + [f"hold left {walk[len(walk) // 2]}; wait 20"]

        out = []
        for name, steps in found.items():
            line = "; ".join(steps)
            d = run(line)
            assert GOALS[name][1](d), f"{name}: sequence does not reach its goal: {d}"
            tol = tolerance(pool, name, line)
            out.append(dict(name=name, steps=steps, expect={k: d[k] for k in
                       ("room", "col", "row", "hp", "guard_hp", "tick", "hash")}, tolerance=tol))
            print(name, tol, "inputs", len(parse(line)))
    (HERE / "fixtures.json").write_text(json.dumps(dict(tick0_hash=TICK0, game_commit="03cc67a", fixtures=out), indent=1) + "\n")
    print(f"wrote {len(out)} fixtures in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    # the adapter leaves one temporary HOME folder behind per start; keep them where they get deleted
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TMPDIR"] = tmp
        main()
