#!/usr/bin/env python3
"""Does a player reach the goal as often with our text as with the game's own screen? Whole Brogue games, played by gruesight's
built-in player (`gruesight play`). See README.md.

  games.py run GAME OUT --model M --first 20000 --games 50 [--base-url URL | --provider openrouter]    resumes: finished games are kept
  games.py score OUT --model M

Stdlib only."""
import argparse, collections, concurrent.futures, json, pathlib, random, re, subprocess, threading, time

import compare as c

VIEWS = {"text": "text", "screenshot": "picture"}  # view: what `[store] sees` says
STEPS, KEEP, MARGIN, FEWEST = 30, 3, 10, 0.2
GOAL_EVENT = "depth[place=Depth 2]"

SYSTEM = f"""You are playing Brogue, a turn-based dungeon crawler seen from above on a grid of squares. The game is frozen between your steps.
Your goal: find the stairs down on this level and walk onto them. The dungeon exit you start beside is sealed and is not the way. You start on level 1 and win by arriving on level 2 alive. You have {STEPS} steps, and one step can hold many moves, so explore quickly.

- Use the `step` tool for every action. One tick is one key press: `hold right 5` walks five squares right. Every move needs the word `hold` and a number: `hold down 3`, never `down 3`. Join moves with `;`, as in `hold right 5; hold upright 2; hold up 3`. Short moves are safer when a creature is near.
- Buttons: up, down, left, right, upleft, upright, downleft, downright; search (`hold search 5` looks for hidden doors); rest; yes and no (answer a question the game asks; yes also dismisses --MORE--).
- You can't step diagonally past the corner of a wall. Walk into a closed door to open it, into a creature to attack it, onto an item to pick it up.
- The level is hidden until you explore it. Unexplored places lie behind doors and at the ends of corridors.
- You can only look back at your last {KEEP} steps, so say in a few words what you are doing and where you want to go next, together with each step.
Start with `look`. Then send one step at a time and read its result."""


def play(a, seed, view, tmp):
    """One game through gruesight: its row, or None if the player failed (the model was away) before the game was decided."""
    cfg = tmp / f"{view}.toml"
    new = subprocess.run([a.gruesight, "new", a.game, "--seed", str(seed), "--config", cfg], capture_output=True, text=True, check=True)
    return finish(a, pathlib.Path(re.match(r"run (.+)", new.stdout)[1]), seed, view, tmp / f"{view}.txt", STEPS, ["--stop-on", GOAL_EVENT, "--stop-on", "death"], lambda run: outcome(c.read(run / "trace.jsonl")))


def finish(a, run, seed, view, system, steps, stops, outcome):
    """Let the player play an open run, and return its row."""
    cmd = [a.gruesight, "play", "--run", run, "--game", a.game, "--provider", a.provider, "--model", a.model, "--system", system, "--prompt", "Play now.",
           "--max-acts", str(steps), "--max-turns", str(3 * steps), *stops, *(["--reasoning", a.reasoning] if a.reasoning else []),
           *(["--host", a.host] if a.host else []), *(["--allow-paid", "--max-cost-usd", str(a.max_game_usd)] if a.max_game_usd else [])]
    out = subprocess.run([*cmd, *(["--base-url", a.base_url] if a.base_url else [])], capture_output=True, text=True)
    subprocess.run([a.gruesight, "daemon", "stop", run], capture_output=True)
    seg = json.loads((run / "play/config.json").read_text())["segments"][-1]
    if seg["stop_reason"].startswith("error"):
        print(seed, view, out.stderr.strip()[:300], flush=True)
        return None
    return {"seed": seed, "view": view, **outcome(run), "stop": seg["stop_reason"], **{k: seg["totals"][k] for k in ("acts", "requests", "tool_errors", "input_tokens", "output_tokens", "cost_usd")},
            "ticks": seg["to_tick"], "seconds": round(time.time() - time.mktime(time.strptime(run.name[:15], "%Y%m%dT%H%M%S")) + time.timezone), "run": str(run)}


def outcome(trace):
    """Reached: level 2 came before any death."""
    for e in trace:
        if e.get("type") == "event" and e["kind"] == "death":
            return {"reached": False, "died": True}
        if e.get("type") == "event" and e["kind"] == "depth" and e["data"]["place"] == "Depth 2":
            return {"reached": True, "died": False}
    return {"reached": False, "died": False}


def games_file(out, model):
    return out / ("games-" + re.sub(r"[^\w.-]+", "_", model) + ".jsonl")


def setup(a, system, config):
    """The two views' prompt and run config, the same but for what the player sees."""
    if a.provider == "openrouter" and not a.model.endswith(":free") and not (a.max_game_usd and a.max_usd):
        raise SystemExit("a paid model needs --max-game-usd and --max-usd")
    a.out, a.game = a.out.resolve(), a.game.resolve()
    a.out.mkdir(parents=True, exist_ok=True)
    for view, sees in VIEWS.items():
        (a.out / f"{view}.toml").write_text(f'[store]\n{config}sees = "{sees}"\n')
        (a.out / f"{view}.txt").write_text(system + ("\n\n" + c.SCREEN + " Black parts of the map are unexplored." if view == "screenshot" else ""))


def run(a):
    setup(a, SYSTEM, f'step_budget = {STEPS}\nbudget_shown = "every_step"\nhistory_steps = {KEEP}\ncontinue_until_budget = true\n')
    play_all(a, range(a.first, a.first + a.games), lambda seed, view: play(a, seed, view, a.out))


def play_all(a, seeds, play_one):
    """Every dungeon with both views, several at once, within the money and time limits. Finished games are kept."""
    path, lock, stop = games_file(a.out, a.model), threading.Lock(), time.time() + 60 * a.minutes
    running, lost = [0], [0.0]
    done = {(r["seed"], r["view"]) for r in c.read(path)}
    todo = [(s, v) for s in seeds for v in (list(VIEWS) if s % 2 else list(VIEWS)[::-1]) if (s, v) not in done]

    def one(job):
        if time.time() > stop:
            return
        with lock:  # what is spent, plus the most the games now running can add, stays under the limit
            spent = sum(r.get("cost_usd", 0) for r in c.read(path)) + lost[0]
            if a.max_usd and spent + (running[0] + 1) * a.max_game_usd > a.max_usd:
                return print("not started, the money limit is near:", *job, flush=True)
            running[0] += 1
        row = None
        try:
            row = play_one(*job)
        except (subprocess.CalledProcessError, OSError, ValueError) as e:  # one broken game must not stop the others
            print(*job, "could not be played:", e, flush=True)
        finally:
            with lock, path.open("a") as f:
                running[0] -= 1
                if row:
                    f.write(json.dumps(row) + "\n")
                else:
                    lost[0] += a.max_game_usd or 0  # a failed game may have cost something: count the most it can
        if row:
            print({k: row[k] for k in ("seed", "view", "reached", "stop", "acts", "requests", "tool_errors", "output_tokens", "ticks", "seconds")}, flush=True)

    with concurrent.futures.ThreadPoolExecutor(a.workers) as pool:
        list(pool.map(one, todo))


def report(out, model, goal="reached level 2"):
    by = collections.defaultdict(dict)
    for r in c.read(games_file(out, model)):
        by[r["seed"]][r["view"]] = r
    pairs = [g for g in by.values() if len(g) == 2]
    mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")
    print(f"{model}: {len(pairs)} dungeons played with both views\n| | " + " | ".join(VIEWS) + " |\n|---|---|---|")
    col = lambda name, f: print(f"| {name} | " + " | ".join(f([g[v] for g in pairs]) for v in VIEWS) + " |")
    col(goal, lambda rs: f"{sum(r['reached'] for r in rs)} ({100 * mean([r['reached'] for r in rs]):.0f}%)")
    col("died", lambda rs: str(sum(r["died"] for r in rs)))
    for k in ("acts", "ticks", "requests", "tool_errors", "input_tokens", "output_tokens", "seconds"):
        col(f"{k}, mean", lambda rs: f"{mean([r[k] for r in rs]):.1f}")
    diffs = [100 * (g["text"]["reached"] - g["screenshot"]["reached"]) for g in pairs]
    print(f"only the text reached it: {sum(d > 0 for d in diffs)}; only the screenshot: {sum(d < 0 for d in diffs)}")
    lo, hi = c.interval(diffs, random.Random(0))
    print(f"text minus screenshot, reaching the goal: {mean(diffs):+.1f} points, 95% interval {lo:+.1f} to {hi:+.1f}")
    if max(mean([g[v]["reached"] for g in pairs]) for v in VIEWS) < FEWEST:
        return print(f"no verdict: neither view reached the goal in {100 * FEWEST:.0f}% of the dungeons, so the test is too hard to tell them apart")
    print(f"at least as good (interval above -{MARGIN}): {'PASS' if lo > -MARGIN else 'FAIL'}; better (interval above 0): {'yes' if lo > 0 else 'not shown'}")


def player_options(q):
    q.add_argument("game", type=pathlib.Path); q.add_argument("out", type=pathlib.Path); q.add_argument("--model", required=True); q.add_argument("--gruesight", default="gruesight")
    q.add_argument("--provider", choices=("local", "openrouter"), default="local"); q.add_argument("--base-url"); q.add_argument("--host", help="OpenRouter: the one host to use"); q.add_argument("--reasoning", choices=("none", "low", "medium", "high"))
    q.add_argument("--max-usd", type=float, help="paid models: the most this file's games may cost together"); q.add_argument("--max-game-usd", type=float, help="paid models: the most one game may cost")
    q.add_argument("--workers", type=int, default=1); q.add_argument("--minutes", type=float, default=60, help="start no game after this long")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("run"); player_options(q)
    q.add_argument("--first", type=int, required=True, help="first dungeon seed"); q.add_argument("--games", type=int, required=True)
    r = s.add_parser("score"); r.add_argument("out", type=pathlib.Path); r.add_argument("--model", required=True)
    a = p.parse_args()
    run(a) if a.cmd == "run" else report(a.out, a.model)
