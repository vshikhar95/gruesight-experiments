#!/usr/bin/env python3
"""Can a player walk to something it can already see, with our text as well as with the game's own screen? Short Brogue tasks, played by
gruesight's built-in player (`gruesight play`). See README.md, part 3.

  reach.py starts GAME OUT [--first 0] [--n 100]    find the starts: each its own dungeon, the target in view, no enemy in view
  reach.py run GAME OUT --model M [options]         play each start with both views; resumes: finished ones are kept
  reach.py score OUT --model M

Stdlib only."""
import argparse, concurrent.futures, itertools, json, pathlib, random, re, subprocess

import compare as c
import games as g

STEPS, NEAR, FAR, TRIES = 10, 8, 25, 20  # steps the player gets; walking distance of a target at the start; dungeons searched for one start
KINDS = ("item", "down", "item", "up")

SYSTEM = f"""You are playing Brogue, a turn-based dungeon crawler seen from above on a grid of squares. The game is frozen between your steps.
Your goal: walk onto the {{target}}. You can see it from where you start. You have {STEPS} steps, and one step can hold many moves.

- Use the `step` tool for every action. One tick is one key press: `hold right 5` walks five squares right. Every move needs the word `hold` and a number: `hold down 3`, never `down 3`. Join moves with `;`, as in `hold right 5; hold upright 2; hold up 3`.
- Buttons: up, down, left, right, upleft, upright, downleft, downright; search; rest; yes and no. If the game asks a question, nothing else works until you answer it: `hold yes 1` or `hold no 1`.
- You can't step diagonally past the corner of a wall. Walk into a closed door to open it, into a creature to attack it, onto an item to pick it up, onto stairs to take them.
- Say in a few words where you are going, together with each step.
Start with `look`. Then send one step at a time and read its result. When you have reached the {{target}}, stop: answer without a step."""


def target_in(card, kind, near=NEAR):
    """A thing of this kind in plain view (remembered ones are drawn almost black on the screen), the only one of its name, `near` to FAR steps away over known safe squares."""
    names = [t["name"] for t in card["things"]]
    for t in card["things"]:
        if t["kind"] == kind and t["visible"] and names.count(t["name"]) == 1 and not (kind == "up" and card["depth"] == 1):  # level 1's way up is sealed
            steps = c.first_steps(card, t["x"], t["y"])[0]
            if steps and near <= steps <= FAR:
                return {"kind": kind, "name": re.sub(r"^(an?|the|some) ", "", t["name"]), "x": t["x"], "y": t["y"], "steps": steps}


def one_start(job):
    """Start number i: the first of its own dungeons (TRIES seeds from first + TRIES * i on) where a target of its kind turns up."""
    game, first, i = job
    kind = KINDS[i % len(KINDS)]
    for seed in range(first + TRIES * i, first + TRIES * (i + 1)):
        rng, depth, game_, keys = random.Random(seed), 1 + (i // len(KINDS)) % 3 if kind != "up" else 2 + (i // len(KINDS)) % 2, c.Game(game, seed), []
        near = rng.randint(NEAR, NEAR + 4) if kind == "up" else NEAR  # or the stairs you came by would always be exactly NEAR steps away
        while len(keys) < 1000:
            card = game_.card()
            if card["hp"] <= 0:
                break
            found = not card["asking"] and card["depth"] == depth and not any(t["kind"] == "enemy" for t in card["things"]) and target_in(card, kind, near)
            if found:
                game_.close()
                return {"seed": seed, "keys": keys, "x": card["x"], "y": card["y"], "depth": depth, "target": found}
            keys.append(("yes" if keys and keys[-1] == "no" else "no") if card["asking"] else c.wander(card, rng, depth))
            game_.press(keys[-1])
        game_.close()
    print(f"no start {i}")


def starts(game, out, first, n):
    out.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ProcessPoolExecutor() as pool:
        rows = [r for r in pool.map(one_start, [(game, first, i) for i in range(n)]) if r]
    (out / "starts.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(len(rows), "starts;", {k: sum(r["target"]["kind"] == k for r in rows) for k in sorted(set(KINDS))}, "steps away:", sorted(r["target"]["steps"] for r in rows))


def reached(game, start, inputs):
    """Play the keys again: did the player stand on the target (or take the stairs) at any moment after the start?"""
    keys = [k for s in inputs for k in [s["buttons"]] * s["frames"]]
    at, t, game_, before = len(start["keys"]) + 1, start["target"], c.Game(game, start["seed"]), None
    try:
        for n, buttons in enumerate(keys, 1):
            game_.tick = game_.call(op="step", buttons=buttons, frames=1)["tick"]
            if n < at:
                continue
            card = game_.card()
            if n == at:
                assert (card["x"], card["y"], card["depth"]) == (start["x"], start["y"], start["depth"]), "the run did not begin at the start"
            elif card["hp"] <= 0:
                return {"reached": False, "died": True}
            elif (card["x"], card["y"], card["depth"]) == (t["x"], t["y"], start["depth"]) or (  # taking stairs, not jumping into a chasm: from beside them
                    t["kind"] != "item" and before[2] == start["depth"] != card["depth"] and max(abs(before[0] - t["x"]), abs(before[1] - t["y"])) <= 1):
                return {"reached": True, "died": False, "keys_used": n - at}
            before = card["x"], card["y"], card["depth"]
        return {"reached": False, "died": False}
    finally:
        game_.close()


def play(a, start, view):
    new = subprocess.run([a.gruesight, "new", a.game, "--seed", str(start["seed"]), "--config", a.out / f"{view}.toml"], capture_output=True, text=True, check=True)
    run = pathlib.Path(re.match(r"run (.+)", new.stdout)[1])
    for i in range(0, len(start["keys"]), 500):  # one action holds at most 600 ticks
        walk = "; ".join(f"hold {b} {len(list(k))}" for b, k in itertools.groupby(start["keys"][i:i + 500]))
        subprocess.run([a.gruesight, "act", run, "--game", a.game, walk], capture_output=True, text=True, check=True)
    subprocess.run([a.gruesight, "act", run, "--game", a.game, "wait 1"], capture_output=True, text=True, check=True)  # no time passes; the player's first look then says nothing about the walk
    system = a.out / f"{view}-{start['seed']}.txt"
    system.write_text((a.out / f"{view}.txt").read_text().replace("{target}", start["target"]["name"]))
    return g.finish(a, run, start["seed"], view, system, STEPS, [], lambda run: reached(a.game, start, c.read(run / "inputs.jsonl")))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("starts"); q.add_argument("game", type=pathlib.Path); q.add_argument("out", type=pathlib.Path); q.add_argument("--first", type=int, required=True, help="first dungeon seed"); q.add_argument("--n", type=int, default=100)
    g.player_options(s.add_parser("run"))
    r = s.add_parser("score"); r.add_argument("out", type=pathlib.Path); r.add_argument("--model", required=True)
    a = p.parse_args()
    if a.cmd == "starts":
        starts(a.game, a.out, a.first, a.n)
    elif a.cmd == "run":
        g.setup(a, SYSTEM, "")
        by = {r["seed"]: r for r in c.read(a.out / "starts.jsonl")}
        g.play_all(a, by, lambda seed, view: play(a, by[seed], view))
    else:
        g.report(a.out, a.model, "reached the target")
