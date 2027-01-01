#!/usr/bin/env python3
"""Which players get down to level 4 of a Brogue dungeon? Any player, many dungeons, one goal and one limit in keys. See README.md.

  dungeons.py run GAME OUT --player builtin --model M --provider openrouter --seeds 500-503    resumes: finished games are kept
  dungeons.py run GAME OUT --player claude --model haiku --seeds 500-503                       Claude Code, signed in on this machine
  dungeons.py run GAME OUT --player decide --policy nemotron-turns --seeds 500-503                   a decision model, one key at a time
  dungeons.py run GAME OUT --player script --seeds 500-503                                     no model: presses the game's auto-explore and travel keys
  dungeons.py person GAME OUT RUN --try 1                                                      a game recorded by adapters/brogue/playtrace/record.py
  dungeons.py score OUT
  dungeons.py review GAME OUT DEST                                                             everything a playtest reviewer needs, copied to DEST

Stdlib only."""
import argparse, collections, concurrent.futures, itertools, json, os, pathlib, re, shutil, subprocess, sys, threading, time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "text-vs-screenshot"))
import compare as c

KEYS, LEVEL = 600, 4  # the limit and the goal for everyone
GOAL = f"get down to level {LEVEL} alive. You start on level 1; each level has stairs down somewhere. You win by arriving on level {LEVEL} alive"
CONFIG = f"""[store]
goal = "depth[place=Depth {LEVEL}]"
goal_text = "{GOAL[0].upper() + GOAL[1:]}."
lose = "death"
tick_budget = {KEYS}
"""
BUTTONS = """- Moving: up, down, left, right, upleft, upright, downleft, downright. Walk into a closed door to open it, into a creature to attack it, onto an item to pick it up. You can't step diagonally past the corner of a wall.
- Many turns with one key: explore (walks to unseen places, picks up items, fights what stands next to you), travel_down and travel_up (go to stairs you have seen and take them), rest_until_better. The first press of explore or travel only marks the way, the next one goes. Each stops when a creature comes into view.
- One turn: rest, search (looks for hidden doors; five in a row look harder).
- Items: inventory (what you carry), apply (eat, drink, read, zap), equip, unequip, throw, throw_again, drop, swap (back to the last weapon or armor), call (name an item), relabel. They open a list: press the letter button of the line, letter_a to letter_z, or no to close it. In the inventory a letter describes the item.
- Aiming a throw, staff or wand: the direction buttons or next_target move the cursor, yes fires, no stops.
- look: moves a cursor over the map and describes what is under it; yes walks there, no puts it away.
- yes and no answer a question; yes also dismisses --MORE--. To read: help, discoveries, messages (page_up, page_down), feats. erase deletes a typed letter."""
RULES = f"""You are playing Brogue, a turn-based dungeon crawler seen from above on a grid of squares. The game is frozen between your steps.
Your goal: {GOAL}. The dungeon exit you start beside is sealed and is not the way. You have {KEYS} key presses in all, however many you put in one step.

Use the `step` tool for every action. One tick is one key press: `hold right 5` walks five squares right. Every key needs the word `hold` and a number: `hold explore 1`, never `explore`. Join keys with `;`, as in `hold right 5; hold upright 2` or `hold throw 1; hold letter_c 1`.
A step runs to its end even if a creature appears on the way, unless you begin it with `stop-if creature_seen;`, as in `stop-if creature_seen; hold right 10; hold up 5`. Then the rest of the step is dropped and you decide again.
The keys are all the game's own commands:
{BUTTONS}
Each level is hidden until you explore it. Deeper levels have stronger creatures, so look after your health and use what you find.
Say in a few words what you are doing and where you want to go next, together with each step.
Start with `look`. Then send one step at a time and read its result. Keep playing until the game is over."""
STEP = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0), "upleft": (-1, -1), "downleft": (-1, 1), "upright": (1, -1), "downright": (1, 1)}
ENDS = {"goal_reached": "reached", "lost": "died", "tick_budget": "out of keys"}


# ---- players: each plays an open run to its end ----
def builtin(a, run):
    (run / "rules.txt").write_text(RULES)
    paid = ["--allow-paid", "--max-cost-usd", str(a.max_game_usd)] if a.max_game_usd else []
    return [a.playtrace, "play", "--run", run, "--game", a.game, "--provider", a.provider, "--model", a.model, "--system", run / "rules.txt", "--prompt", "Play now.",
            "--max-acts", str(KEYS), "--max-turns", str(3 * KEYS), *(["--base-url", a.base_url] if a.base_url else []), *(["--host", a.host] if a.host else []), *paid], {}


def claude(a, run):
    env = {"PLAYTRACE_BIN": a.playtrace, "PLAYTRACE_ROLE": "player", "PLAYTRACE_RUN": str(run), "PLAYTRACE_GAME": str(a.game), "PLAYTRACE_MODEL": a.model}
    return [HERE.parents[1] / "players/claude-mcp/run-child.sh", str(3 * KEYS), RULES, "--output-format", "stream-json", "--verbose"], env


def decide(a, run):
    goal = json.dumps(["python3", str(HERE.parents[1] / "plugins/fixed_goal.py"), GOAL + ". The buttons:\n" + BUTTONS])
    plugins = run / "plugins.toml"
    plugins.write_text((HERE.parents[1] / "plugins/players.toml").read_text().replace('"systemone_policy.py"', json.dumps(str(HERE.parents[1] / "plugins/systemone_policy.py")))
                       + f"\n[planners.fixed]\ncmd = {goal}\n")
    return [a.playtrace, "autoplay", run, "--game", a.game, "--policy", a.policy, "--planner", "fixed", "--planner-on", "scene", "--planner-every", "0", "--plugins", plugins,
            "--action-space", "combos", "--combo", "1", "--interval", "1", "--reaction", "0", "--max-time", str(KEYS)], {}


def script_keys(game, seed):
    """No model: rest when hurt, hit what is next to you, take stairs that are in sight, else auto-explore. It never uses an item. It plays the game on its own, and its keys are then given to the run."""
    g, keys, searched, turn, same = c.Game(game, seed), [], 0, None, 0
    try:
        while len(keys) < KEYS:
            view = g.call(op="perceive", mode="assisted")
            text, card = view["text"] if isinstance(view["text"], str) else "\n".join(view["text"]), view["ui"]["card"]
            if card["hp"] <= 0 or card["depth"] >= LEVEL:
                break
            now = re.search(r"Turn (\d+)", text)[1]
            turn, same = now, same + 1 if now == turn else 0  # presses that passed no time: a mark, a question, or a dead end
            foes = [x for x in card["things"] if x["kind"] == "enemy"]
            near = next((b for b, (x, y) in STEP.items() for f in foes if (f["x"], f["y"]) == (card["x"] + x, card["y"] + y) and card["open"][b]), None)
            if card["asking"]:
                key = "yes" if same % 2 else "no"
            elif near:
                key = near
            elif card["hp"] < 0.6 * card["max_hp"] and not foes:
                key = "rest_until_better"
            elif same > 6 or "I see no path for further exploration" in text and not any(x["kind"] == "down" for x in card["things"]):
                key = "search"
            elif any(x["kind"] == "down" for x in card["things"]) and same < 4:
                key = "travel_down"
            else:
                key = "explore"
            keys.append(key)
            g.press(key)
        return keys
    finally:
        g.close()


def holds(keys):
    """Keys as `hold` inputs, equal ones joined."""
    return [f"hold {b} {len(list(k))}" for b, k in itertools.groupby(keys)]


def play(a, seed):
    """One game: its row, or None if the player failed before the game was decided (it is then played again on the next call)."""
    cfg = a.out / f"{a.player}.toml"
    cfg.write_text(CONFIG)
    new = subprocess.run([a.playtrace, "new", a.game, "--seed", str(seed), "--config", cfg], capture_output=True, text=True, check=True)
    run, began = pathlib.Path(re.match(r"run (.+)", new.stdout)[1]).resolve(), time.time()
    if a.player == "script":
        keys = script_keys(a.game, seed)
        for i in range(0, len(keys), 500):  # one action holds at most 600 ticks
            subprocess.run([a.playtrace, "act", run, "--game", a.game, "; ".join(holds(keys[i:i + 500]))], capture_output=True, text=True, check=True)
        code, err = 0, ""
    else:
        cmd, env = {"builtin": builtin, "claude": claude, "decide": decide}[a.player](a, run)
        with (run / ("claude-output.jsonl" if a.player == "claude" else "player-output.txt")).open("w") as out:
            p = subprocess.run([str(x) for x in cmd], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.PIPE, text=True, env={**os.environ, **env})
        code, err = p.returncode, p.stderr
        subprocess.run([a.playtrace, "daemon", "stop", run], capture_output=True)
    row = {"player": a.name, "seed": seed, **outcome(c.read(run / "trace.jsonl")), **spent(run), "seconds": round(time.time() - began), "run": str(run)}
    if row["end"] == "unfinished":
        print(a.name, seed, f"stopped early (code {code}):", err.strip()[-300:], "run", run, flush=True)
        return None, row.get("cost_usd", 0)
    return row, 0


def outcome(trace, limit=KEYS):
    """How a game ended, read from its events; the run's own reason must agree. A person's run has no goal of its own, so the limit is applied here."""
    reason = next((e["data"].get("reason") for e in trace if e.get("kind") == "run_end"), None)
    first = lambda ok: next((e["tick"] for e in trace if e.get("type") == "event" and ok(e)), None)
    dead, down = first(lambda e: e["kind"] == "death"), first(lambda e: e["kind"] == "depth" and e["data"]["place"] == f"Depth {LEVEL}")
    last = max((e["tick"] for e in trace if "tick" in e), default=0)
    if down is not None and (dead is None or down < dead) and (limit is None or down <= limit):
        end, keys = "reached", down
    elif dead is not None and (limit is None or dead <= limit):
        end, keys = "died", dead
    elif limit is not None and last >= limit:
        end, keys = "out of keys", limit
    elif reason == "player_stuck":  # talked but sent no step, also after reminders: a fault of the player, so it counts
        end, keys = "gave up", last
    else:
        end, keys = "unfinished", last
    if reason in ENDS and ENDS[reason] != end:
        raise ValueError(f"the run says {reason}, its events say {end}")
    deepest = max((int(e["data"]["place"].split()[1]) for e in trace if e.get("kind") == "depth" and e["tick"] <= keys), default=1)
    return {"end": end, "reached": end == "reached", "keys": keys, "level": deepest}


def spent(run):
    """Requests, tokens and money, from whichever file this player leaves."""
    out = collections.Counter()
    for f in (run / "play/log.jsonl", run / "autoplay/turns.jsonl"):
        for t in c.read(f):
            if t.get("role") == "planner":
                continue
            out["requests"] += 1
            for k in ("input_tokens", "output_tokens"):
                out[k] += (t.get("usage") or {}).get(k) or 0
            out["cost_usd"] += t.get("cost_usd") or 0
    for m in c.read(run / "claude-output.jsonl") if (run / "claude-output.jsonl").exists() and not out else []:
        if m.get("type") == "result":  # Claude Code: the plan pays, so its price is only what the tokens would have cost
            u = m.get("usage") or {}
            out["requests"] += m.get("num_turns") or 0
            out["input_tokens"] += sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            out["output_tokens"] += u.get("output_tokens") or 0
            out["plan_usd"] += m.get("total_cost_usd") or 0
    return {k: round(v, 6) for k, v in out.items()}


# ---- many games ----
def run_all(a):
    if a.player == "builtin" and a.provider == "openrouter" and not a.model.endswith(":free") and not (a.max_usd and a.max_game_usd):
        raise SystemExit("a paid model needs --max-usd and --max-game-usd")
    a.game, a.out = a.game.resolve(), a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=True)
    a.name = a.name or {"script": "script", "decide": a.policy}.get(a.player, a.model)
    path, lock, running, lost = a.out / "games.jsonl", threading.Lock(), [0], [0.0]
    mine = lambda: [r for r in c.read(path) if r["player"] == a.name]
    done = {r["seed"] for r in mine()}
    broken = a.out / "lost.jsonl"  # money spent on games that broke: it counts against --max-usd in a later run too
    lost[0] = sum(r["cost_usd"] for r in c.read(broken) if r["player"] == a.name)

    def one(seed):
        with lock:  # what is spent, plus the most the games now running can add, stays under the limit
            if a.max_usd and sum(r.get("cost_usd", 0) for r in mine()) + lost[0] + (running[0] + 1) * a.max_game_usd > a.max_usd:
                return print("not started, the money limit is near:", seed, flush=True)
            running[0] += 1
        row, wasted = None, a.max_game_usd or 0  # a game that breaks may have cost up to its limit
        try:
            row, wasted = play(a, seed)
        except (subprocess.CalledProcessError, OSError, ValueError) as e:
            print(a.name, seed, "could not be played:", e, (getattr(e, "stderr", "") or "")[-300:], flush=True)
        finally:
            with lock, path.open("a") as f:
                running[0] -= 1
                lost[0] += wasted
                if row:
                    f.write(json.dumps(row) + "\n")
                elif wasted:
                    with broken.open("a") as b:
                        b.write(json.dumps({"player": a.name, "seed": seed, "cost_usd": wasted}) + "\n")
        if row:
            print({k: row[k] for k in ("player", "seed", "end", "keys", "seconds")}, flush=True)

    with concurrent.futures.ThreadPoolExecutor(a.workers) as pool:
        list(pool.map(one, [s for s in a.seeds if s not in done]))


def person(a):
    """Add a person's recorded game. Which try it was, and whether they knew of a limit, is part of the row."""
    run, a.out = a.run.resolve(), a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=True)
    trace = c.read(run / "trace.jsonl")
    seed = c.read(run / "trace.jsonl")[0].get("seed", a.seed) if a.seed is None else a.seed
    if seed is None:
        raise SystemExit("this run doesn't name its dungeon: pass --seed")
    row = {"player": a.name, "seed": seed, **outcome(trace, None if a.no_limit else KEYS), "try": getattr(a, "try"), "limit": None if a.no_limit else KEYS, "run": str(run)}
    if any((r["player"], r["seed"], r.get("try")) == (row["player"], seed, row["try"]) for r in c.read(a.out / "games.jsonl")):
        raise SystemExit("this game is already in the results")
    with (a.out / "games.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    print(row)


def score(out):
    by = collections.defaultdict(list)
    for r in c.read(out / "games.jsonl"):
        by[r["player"]].append(r)
    fair = lambda r: r.get("try", 1) == 1 and r.get("limit", KEYS) == KEYS
    mean = lambda xs: f"{sum(xs) / len(xs):.0f}" if xs else "-"
    print(f"Reached level {LEVEL} alive within {KEYS} keys.\n\n| Player | Games | Reached | Died | Out of keys | Gave up | Deepest level, mean | Keys when reached, mean | Requests, mean | Tokens in / out, mean | Cost |\n|---|---|---|---|---|---|---|---|---|---|---|")
    for name, rows in by.items():
        rs = [r for r in rows if fair(r)]
        n = collections.Counter(r["end"] for r in rs)
        tokens = f"{mean([r['input_tokens'] for r in rs])} / {mean([r['output_tokens'] for r in rs])}" if rs and all("input_tokens" in r for r in rs) else "-"
        cost = f"${sum(r.get('cost_usd', 0) + r.get('plan_usd', 0) for r in rs):.2f}" + (" (plan)" if any("plan_usd" in r for r in rs) else "")  # a plan player's is what the tokens would have cost
        print(f"| {name} | {len(rs)} | {n['reached']} | {n['died']} | {n['out of keys']} | {n['gave up']} | {sum(r['level'] for r in rs) / len(rs) if rs else 0:.1f} | {mean([r['keys'] for r in rs if r['reached']])} | {mean([r['requests'] for r in rs if 'requests' in r])} | {tokens} | {cost} |")
    seeds = sorted({r["seed"] for rows in by.values() for r in rows})
    print("\n| Dungeon | " + " | ".join(by) + " |\n|---|" + "---|" * len(by))
    cell = lambda r: f"{r['end']} at {r['keys']}, level {r['level']}" + ("" if fair(r) else f" (try {r.get('try', 1)}{', no limit' if r.get('limit', KEYS) is None else ''}: not counted above)")
    for s in seeds:
        print(f"| {s} | " + " | ".join("; ".join(cell(r) for r in rows if r["seed"] == s) or "-" for rows in by.values()) + " |")


# ---- what a playtest reviewer reads ----
def said(run):
    """{tick after a step: what the player said with it}, from the built-in player's transcript or Claude Code's output; empty for the rest."""
    out, after = {}, {}
    for t in c.read(run / "play/log.jsonl"):
        after.update({k["id"]: k["envelope"].get("tick_after") for k in t.get("calls") or [] if k["name"] == "step" and k.get("envelope")})
    for m in c.read(run / "play/transcript.jsonl"):
        for k in m.get("calls") or []:
            if after.get(k["id"]) is not None:
                out[after[k["id"]]] = m.get("text") or ""
    words, asked = "", {}
    f = run / "claude-output.jsonl"
    for m in c.read(f) if f.exists() and not after else []:
        content = (m.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if b.get("type") == "text":
                words += b["text"]
            elif b.get("type") == "tool_use" and b["name"].endswith("step"):
                asked[b["id"]], words = words, ""
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in asked:
                text = b["content"] if isinstance(b["content"], str) else "".join(x.get("text", "") for x in b["content"])
                if tick := re.search(r"^tick (\d+)", text, re.M):
                    out[int(tick[1])] = asked[b["tool_use_id"]]
    return out


def steps(run):
    """[(first key, last key, keys, words)]. Where the player's own steps aren't known (a person, a script, one key at a time), equal keys in a row are one step."""
    keys = [b for i in c.read(run / "inputs.jsonl") for b in ["+".join(i["buttons"]) or "wait"] * i["frames"]]
    words = said(run)
    ends = sorted(t for t in words if 0 < t <= len(keys)) or list(itertools.accumulate(len(list(g)) for _, g in itertools.groupby(keys)))
    if ends and ends[-1] < len(keys):
        ends.append(len(keys))
    return [(a, b, keys[a:b], words.get(b, "")) for a, b in zip([0, *ends], ends) if b > a]


def packet(game, row):
    """One game as a reviewer needs it: every step with the player's words, its keys, what happened, and the text the player then had."""
    run, g = pathlib.Path(row["run"]), c.Game(game, row["seed"])
    text = lambda: (lambda t: t if isinstance(t, str) else "\n".join(t))(g.call(op="perceive", mode="blind")["text"])
    events = [e for e in c.read(run / "trace.jsonl") if e.get("type") == "event" and e["kind"] not in ("act", "decision", "goal", "run_end")]
    try:
        yield {"game": "Brogue CE", **{k: v for k, v in row.items() if k != "run"}, "goal": GOAL, "limit_keys": row.get("limit", KEYS), "start": text()}
        for a, b, keys, words in steps(run):
            for k in keys:
                g.tick = g.call(op="step", buttons=[] if k == "wait" else k.split("+"), frames=1)["tick"]
            yield {"keys_used": b, "said": words, "did": "; ".join(holds(keys)), "events": [{"key": e["tick"], e["kind"]: e["data"]} for e in events if a < e["tick"] <= b], "sees": text()}
    finally:
        g.close()


def review(a):
    """DEST/<dungeon>-<player>/: the run's folder as it is, `result.json` (goal, limit, how it ended, the game's build) and `steps.jsonl` (packet above)."""
    for r in c.read(a.out / "games.jsonl"):
        name, run = re.sub(r"[^\w.-]+", "_", f"{r['seed']}-{r['player']}" + (f"-try{r['try']}" if "try" in r else "")), pathlib.Path(r["run"])
        shutil.copytree(run, a.dest / name, dirs_exist_ok=True, ignore=shutil.ignore_patterns("frames"))
        rows = list(packet(a.game, r))
        (a.dest / name / "steps.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows))
        head = c.read(run / "trace.jsonl")[0]
        (a.dest / name / "result.json").write_text(json.dumps({**r, "run": run.name, "goal": GOAL, "limit_keys": r.get("limit", KEYS), "game_build": head.get("git")}, indent=1) + "\n")
        print(name, len(rows) - 1, "steps")
    shutil.copy(a.out / "games.jsonl", a.dest)


def seeds(text):
    out = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("run"); q.add_argument("game", type=pathlib.Path); q.add_argument("out", type=pathlib.Path); q.add_argument("--player", choices=("builtin", "claude", "decide", "script"), required=True)
    q.add_argument("--seeds", type=seeds, required=True, help="500,502 or 500-503"); q.add_argument("--name", help="the name in the results (default: the model)"); q.add_argument("--model"); q.add_argument("--playtrace", default="playtrace")
    q.add_argument("--provider", choices=("local", "openrouter"), default="openrouter"); q.add_argument("--base-url"); q.add_argument("--host", help="OpenRouter: the one host to use"); q.add_argument("--policy", default="nemotron-turns", help="decide: a policy of plugins/players.toml")
    q.add_argument("--max-usd", type=float, help="paid models: the most this player's games may cost together"); q.add_argument("--max-game-usd", type=float, help="paid models: the most one game may cost"); q.add_argument("--workers", type=int, default=1)
    q = s.add_parser("person"); q.add_argument("game", type=pathlib.Path); q.add_argument("out", type=pathlib.Path); q.add_argument("run", type=pathlib.Path); q.add_argument("--try", type=int, required=True, help="1 if they had never played this dungeon")
    q.add_argument("--name", default="person"); q.add_argument("--seed", type=int); q.add_argument("--no-limit", action="store_true", help="they played without a limit in keys")
    q = s.add_parser("score"); q.add_argument("out", type=pathlib.Path)
    q = s.add_parser("review"); q.add_argument("game", type=pathlib.Path); q.add_argument("out", type=pathlib.Path); q.add_argument("dest", type=pathlib.Path)
    a = p.parse_args()
    if a.cmd == "run" and a.player in ("builtin", "claude") and not a.model:
        p.error("--model is required for this player")
    {"run": run_all, "person": person, "score": lambda a: score(a.out), "review": review}[a.cmd](a)


if __name__ == "__main__":
    main()
