#!/usr/bin/env python3
"""Which players beat the boss of a Slay the Web run? Any player, many seeds, one goal and one limit in presses. See README.md.

  spire.py run GAME OUT --player builtin --model M --provider openrouter --seeds 500-503   resumes: finished games are kept
  spire.py run GAME OUT --player claude --model haiku --seeds 500-503                      Claude Code, signed in on this machine
  spire.py run GAME OUT --player script --seeds 500-503                                    no model: a few fixed rules
  spire.py person GAME OUT RUN --try 1 --seed N                                            a game recorded by adapters/slaytheweb/gruesight/record.py
  spire.py score OUT
  spire.py review GAME OUT DEST                                                            everything a playtest reviewer needs, copied to DEST

Running the players is the dungeon study's code (../dungeons); only the game differs. Stdlib only."""
import collections, json, pathlib, subprocess, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "dungeons"))
import dungeons as d

LIMIT = 600
GOAL = "beat the boss on the last floor"
RULES = f"""You are playing Slay the Web, a turn-based deck builder. The game is frozen between your steps.
Your goal: {GOAL}. You walk up a map of rooms, one floor at a time: fights, campfires and the boss. You have {LIMIT} button presses in all, however many you put in one step.

Use the `step` tool for every action. One tick is one button press. Every button needs the word `hold` and the number 1: `hold card2 1`. Join presses with `;`, as in `hold card1 1; hold enemy2 1; hold end_turn 1`.
The buttons:
- In a fight: card1 to card10 play the card with that number in your hand. A card that hits one enemy needs enemy1 to enemy5 as the next press when more than one enemy lives. cancel drops the chosen card. end_turn ends your turn: the enemies act as announced and you draw a new hand.
- After playing a card the cards after it move up, so their numbers change. When you chain several cards, play the higher numbers first, or send one card at a time.
- After a won fight: pick1 to pick3 add that card to your deck, leave skips it.
- At a campfire: rest, upgrade or remove, one of them once. After upgrade or remove, pick1 to pick40 chooses the card. leave moves on.
- On the map: path1 to path6 go to that room on the next floor.
A button that does nothing right now is ignored.
Say in a few words what you are doing and why, together with each step.
Start by reading the screen you are given. Then send one step at a time and read its result. Keep playing until the game is over."""


class Game:
    """The adapter, spoken to directly: for the player without a model and for the review."""

    def __init__(self, folder, seed):
        self.p = subprocess.Popen(["sh", str(pathlib.Path(folder) / "gruesight/run.sh")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.n = 0
        self.call(op="hello")
        self.call(op="reset", seed=seed, start="default", settings={})

    def call(self, **req):
        self.n += 1
        self.p.stdin.write(json.dumps({"id": self.n, **req}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())["ok"]

    def press(self, button):
        """One tick: a button, "a+b" for two held together, or "wait" for none, as the dungeon study's steps write them."""
        self.call(op="step", buttons=[] if button == "wait" else button.split("+"), frames=1)

    def state(self):
        return json.loads(self.call(op="state_dump")["dump"])["game"]

    def text(self):
        t = self.call(op="perceive", mode="blind")["text"]
        return t if isinstance(t, str) else "\n".join(t)

    def close(self):
        self.call(op="quit")
        self.p.wait()


def choose(s):
    """One press by fixed rules: block what is coming, else hit the weakest enemy; take the first reward; rest when below half; go left."""
    g, player = s["g"], s["g"]["player"]
    dungeon = g["dungeon"]
    room = dungeon["graph"][dungeon["y"]][dungeon["x"]]["room"]
    living = [(i, m) for i, m in enumerate(room.get("monsters", [])) if m["currentHealth"] > 0]
    if room["type"] == "monster" and living:
        if s["selected"]:
            return f"enemy{min(living, key=lambda x: x[1]['currentHealth'])[0] + 1}"
        incoming = sum((m["intents"][m["nextIntent"]] or {}).get("damage", 0) for _, m in living if m["intents"])
        can = [(i, c) for i, c in enumerate(g["hand"]) if c["energy"] <= player["currentEnergy"]]
        block = [i for i, c in can if c.get("block") and incoming > player["block"]]
        attack = [i for i, c in can if c["type"] == "attack"]
        best = block or attack or [i for i, c in can if not c.get("block")]
        return f"card{best[0] + 1}" if best else "end_turn"
    if room["type"] == "monster" and not s["left"]:
        return "pick1"
    if room["type"] == "campfire" and not s["left"] and not (room.get("choice") or room.get("reward")):
        if player["currentHealth"] < player["maxHealth"] / 2:
            return "rest"
        return "pick1" if s["choosing"] else "upgrade"
    return "path1"


def script_keys(game, seed):
    """No model. It plays the game on its own, and its presses are then given to the run."""
    g, keys, before, same = Game(game, seed), [], None, 0
    try:
        while len(keys) < LIMIT:
            s = g.state()
            if s["g"]["player"]["currentHealth"] < 1 or all(m["currentHealth"] < 1 for m in s["g"]["dungeon"]["graph"][-1][0]["room"]["monsters"]):
                break
            now = json.dumps(s, sort_keys=True)
            before, same = now, same + 1 if now == before else 0
            # a press that changed nothing (a card that cannot be played, a campfire with nothing left to upgrade)
            key = choose(s) if not same else ("leave" if same % 2 else "end_turn")
            keys.append(key)
            g.press(key)
        return keys
    finally:
        g.close()


def outcome(trace, limit=LIMIT):
    """How a game ended, read from its events; the run's own reason must agree."""
    reason = next((e["data"].get("reason") for e in trace if e.get("kind") == "run_end"), None)
    first = lambda kind: next((e["tick"] for e in trace if e.get("type") == "event" and e["kind"] == kind), None)
    dead, won = first("death"), first("won")
    last = max((e["tick"] for e in trace if "tick" in e), default=0)
    if won is not None and (limit is None or won <= limit):
        end, keys = "reached", won
    elif dead is not None and (limit is None or dead <= limit):
        end, keys = "died", dead
    elif limit is not None and last >= limit:
        end, keys = "out of keys", limit
    elif reason == "player_stuck":
        end, keys = "gave up", last
    else:
        end, keys = "unfinished", last
    if reason in d.ENDS and d.ENDS[reason] != end:
        raise ValueError(f"the run says {reason}, its events say {end}")
    floor = max((e["data"]["floor"] for e in trace if e.get("kind") == "floor" and e["tick"] <= keys), default=0)
    return {"end": end, "reached": end == "reached", "keys": keys, "level": floor}


def score(out):
    by = collections.defaultdict(list)
    for r in d.c.read(out / "games.jsonl"):
        by[r["player"]].append(r)
    fair = lambda r: r.get("try", 1) == 1 and r.get("limit", LIMIT) == LIMIT
    mean = lambda xs: f"{sum(xs) / len(xs):.0f}" if xs else "-"
    word = lambda end: {"reached": "won", "out of keys": "out of presses"}.get(end, end)
    print(f"Beat the boss within {LIMIT} presses.\n\n| Player | Games | Won | Died | Out of presses | Gave up | Floor reached, mean | Presses when won, mean | Requests, mean | Tokens in / out, mean | Cost |\n|---|---|---|---|---|---|---|---|---|---|---|")
    for name, rows in by.items():
        rs = [r for r in rows if fair(r)]
        n = collections.Counter(r["end"] for r in rs)
        tokens = f"{mean([r['input_tokens'] for r in rs])} / {mean([r['output_tokens'] for r in rs])}" if rs and all("input_tokens" in r for r in rs) else "-"
        cost = f"${sum(r.get('cost_usd', 0) + r.get('plan_usd', 0) for r in rs):.2f}" + (" (plan)" if any("plan_usd" in r for r in rs) else "")
        floor = sum(r["level"] for r in rs) / len(rs) if rs else 0
        print(f"| {name} | {len(rs)} | {n['reached']} | {n['died']} | {n['out of keys']} | {n['gave up']} | {floor:.1f} | {mean([r['keys'] for r in rs if r['reached']])} | {mean([r['requests'] for r in rs if 'requests' in r])} | {tokens} | {cost} |")
    print("\n| Seed | " + " | ".join(by) + " |\n|---|" + "---|" * len(by))
    cell = lambda r: f"{word(r['end'])} at {r['keys']}, floor {r['level']}" + ("" if fair(r) else f" (try {r.get('try', 1)}: not counted above)")
    for s in sorted({r["seed"] for rows in by.values() for r in rows}):
        print(f"| {s} | " + " | ".join("; ".join(cell(r) for r in rows if r["seed"] == s) or "-" for rows in by.values()) + " |")


def packet(game, row):
    """One game as a reviewer needs it: every step with the player's words, its presses, what happened, and the text the player then had."""
    run, g = pathlib.Path(row["run"]), Game(game, row["seed"])
    events = [e for e in d.c.read(run / "trace.jsonl") if e.get("type") == "event" and e["kind"] not in ("act", "decision", "goal", "run_end")]
    try:
        yield {"game": "Slay the Web", **{k: v for k, v in row.items() if k != "run"}, "goal": GOAL, "limit_keys": row.get("limit", LIMIT), "start": g.text()}
        for a, b, keys, words in d.steps(run):
            for k in keys:
                g.press(k)
            yield {"keys_used": b, "said": words, "did": "; ".join(d.holds(keys)), "events": [{"key": e["tick"], e["kind"]: e["data"]} for e in events if a < e["tick"] <= b], "sees": g.text()}
    finally:
        g.close()


def main():
    # the dungeon study's runner, with this game's goal, limit, rules and ways to read a run
    d.KEYS, d.GOAL, d.RULES = LIMIT, GOAL, RULES
    d.CONFIG = f"""[store]
goal = "won"
goal_text = "{GOAL[0].upper() + GOAL[1:]}."
lose = "death"
tick_budget = {LIMIT}
"""
    d.script_keys, d.outcome, d.score, d.packet = script_keys, outcome, score, packet
    d.main()


if __name__ == "__main__":
    main()
