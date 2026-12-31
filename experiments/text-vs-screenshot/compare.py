#!/usr/bin/env python3
"""Does our text show a player as much as the game's own screen? Frozen Brogue positions, one model, three views. See README.md.

  compare.py positions GAME OUT [--n 100] [--first 0]  make the positions (GAME: `playtrace adapter fetch brogue`)
  compare.py ask OUT --provider P --model M          ask a free model about them (resumes where it stopped)
  compare.py score OUT --model M                     score the answers

Stdlib only."""
import argparse, base64, collections, concurrent.futures, http.client, json, os, pathlib, random, re, subprocess, threading, time, urllib.error, urllib.request

DIRS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0), "upleft": (-1, -1), "downleft": (-1, 1), "upright": (1, -1), "downright": (1, 1)}
VIEWS = ("text", "screenshot", "both")
PROVIDERS = {"openrouter": "https://openrouter.ai/api/v1/chat/completions", "nvidia": "https://integrate.api.nvidia.com/v1/chat/completions",
             "local": "http://localhost:11434/v1/chat/completions"}  # Ollama
MARGIN = 10  # points; fixed in README.md before the first model call


# ---- the game ----
class Game:
    def __init__(self, folder, seed):
        self.p = subprocess.Popen(["sh", str(pathlib.Path(folder) / "playtrace/run.sh")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.n = self.tick = 0
        self.call(op="hello")
        self.call(op="reset", seed=seed, start="new", settings={})

    def call(self, **req):
        self.n += 1
        self.p.stdin.write(json.dumps({"id": self.n, **req}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())["ok"]

    def press(self, button):
        self.tick = self.call(op="step", buttons=[button], frames=1)["tick"]

    def card(self):
        return self.call(op="perceive", mode="assisted")["ui"]["card"]

    def close(self):
        self.call(op="quit")
        self.p.wait()


def steps_from(card, x, y, blocked=()):
    """(neighbour x, y, direction) of every step the player knows to be possible and safe from a square."""
    known = card["known"]
    solid = lambda a, b: not (0 <= b < len(known) and 0 <= a < len(known[0])) or known[b][a] == "#"
    for d, (dx, dy) in DIRS.items():
        a, b = x + dx, y + dy
        if not (0 <= b < len(known) and 0 <= a < len(known[0])) or known[b][a] != "." or (a, b) in blocked:
            continue
        if dx and dy and (solid(a, y) or solid(x, b)):
            continue  # no cutting a wall's corner
        yield a, b, d


def distances(card, tx, ty):
    """Steps to (tx, ty) from every square, walking on known safe squares and round creatures."""
    others = {(t["x"], t["y"]) for t in card["things"] if t["kind"] in ("enemy", "other")} - {(tx, ty)}
    dist, todo = {(tx, ty): 0}, collections.deque([(tx, ty)])
    while todo:
        x, y = todo.popleft()
        for a, b, _ in steps_from(card, x, y, others):  # steps are symmetric
            if (a, b) not in dist:
                dist[a, b] = dist[x, y] + 1
                todo.append((a, b))
    return dist


def first_steps(card, tx, ty):
    """(steps, set of directions that start a shortest way there), or (None, empty)."""
    here, dist = (card["x"], card["y"]), distances(card, tx, ty)
    if here not in dist or not dist[here] or card["known"][ty][tx] != ".":
        return None, set()
    others = {(t["x"], t["y"]) for t in card["things"] if t["kind"] in ("enemy", "other")} - {(tx, ty)}
    return dist[here], {d for a, b, d in steps_from(card, *here, others) if dist.get((a, b)) == dist[here] - 1}


def wander(card, rng, depth):
    """One move of a simple explorer: fight what is close, take known stairs down until `depth`, else pick things up, else go where the map is unknown."""
    here, known = (card["x"], card["y"]), card["known"]
    goals = [(t["x"], t["y"]) for t in card["things"] if t["kind"] == "enemy" and t["visible"]] or [(t["x"], t["y"]) for t in card["things"] if t["kind"] == "item"]
    edge = [(x, y) for y, row in enumerate(known) for x, c in enumerate(row) if c == "." and (x, y) != here
            and any(0 <= y + dy < len(known) and 0 <= x + dx < len(row) and known[y + dy][x + dx] == " " for dx, dy in DIRS.values())]
    down = [(t["x"], t["y"]) for t in card["things"] if t["kind"] == "down"]
    if card["depth"] < depth and down:
        goals = [g for g in goals if max(abs(g[0] - here[0]), abs(g[1] - here[1])) <= 3] or down
    away = distances(card, *here)  # steps are symmetric, so one search from here serves every goal
    for group in (goals, edge, down):
        for goal in sorted((g for g in group if g in away or g in goals), key=lambda g: (away.get(g, 0), g)):
            ways = first_steps(card, *goal)[1]
            if ways:
                return rng.choice(sorted(ways))
    return rng.choice(["search", *DIRS])


# ---- questions and their right answers ----
def truth(card, rng):
    near = lambda t: max(abs(t["x"] - card["x"]), abs(t["y"] - card["y"]))
    enemies = sorted((t for t in card["things"] if t["kind"] == "enemy"), key=near)
    out = {"blocked": sorted(d for d, ok in card["open"].items() if not ok), "enemy": ["none"], "health": round(100 * card["hp"] / card["max_hp"])}
    if enemies:
        first = [t for t in enemies if near(t) == near(enemies[0])]
        sign = lambda v, neg, pos: neg if v < 0 else pos if v > 0 else "same"
        out["enemy"] = sorted({t["name"] for t in first})
        out["enemy_side"] = sorted({sign(t["x"] - card["x"], "left", "right") + "/" + sign(t["y"] - card["y"], "up", "down") for t in first})
        out["enemy_steps"] = near(enemies[0])
    names = collections.Counter(t["name"] for t in card["things"])
    targets = []
    for t in card["things"]:
        n, ds = first_steps(card, t["x"], t["y"])
        if names[t["name"]] == 1 and n and n >= 3 and len(ds) <= 3:
            targets.append({"name": re.sub(r"^(an?|the) ", "", t["name"]), "kind": t["kind"], "steps": n, "first": sorted(ds)})
    if targets:
        kind = rng.choice(sorted({t["kind"] for t in targets}))  # by kind first, or the exit wins nearly every time
        out["route"] = rng.choice([t for t in targets if t["kind"] == kind])
    return out


def question(t):
    route = f'\n- "route": you want to walk to the {t["route"]["name"]} by the shortest way over squares you have seen, without entering deep water, a chasm or anything else dangerous. Which direction is your first step?' if "route" in t else ""
    return f"""Answer these questions about this moment:
- "blocked": which of the eight squares next to you can you not step onto, because a wall or another solid thing is there, or because a wall's corner is in the way? List the directions; an empty list if none. A closed door, a chasm, water and a creature do not count as blocked.
- "enemy": the name of the nearest enemy creature you can see, or "none".
- "enemy_side": where that enemy is from you, as two words joined by a slash: "left", "right" or "same" (same column), then "up", "down" or "same" (same row). For example "left/same". Use "none" if there is no enemy.
- "enemy_steps": how many squares away it is, counting a diagonal step as one. 0 if there is no enemy.
- "health": how full your health bar is, in percent.{route}

Directions are: up, down, left, right, upleft, downleft, upright, downright.
End with one JSON object and nothing after it, with exactly these keys: "blocked" (list), "enemy", "enemy_side", "enemy_steps" (number), "health" (number){', "route" (one direction)' if route else ''}."""


RULES = """You are playing Brogue, a turn-based dungeon crawler seen from above on a grid of squares. You see one moment of the game. You can step to any of the eight squares next to you, except that you can't step diagonally past the corner of a wall. Unexplored parts of the level are not shown."""
SCREEN = """The screenshot is the game's own screen. The sidebar on the left lists you first, then the creatures and things in view, each with its picture. The map is to the right of the sidebar. The screen is 100 columns wide and 34 rows high, so one map square is 1 column by 1 row: 16 pixels wide and about 29 pixels high. Brighter squares are in view now; dim ones are remembered."""


def score(t, a):
    """Per question: 1 right, 0 wrong. A question that does not apply is absent."""
    a = a if isinstance(a, dict) else {}
    word = lambda v: re.sub(r"^(an?|the) ", "", str(v).strip().lower())
    number = lambda v: float(m[1]) if not isinstance(v, bool) and (m := re.fullmatch(r"(\d+(?:\.\d+)?) *%?", str(v).strip())) else None
    blocked = a.get("blocked")
    out = {"blocked": isinstance(blocked, list) and sorted({word(b) for b in blocked}) == t["blocked"],
           "enemy": word(a.get("enemy")) in t["enemy"],
           "health": number(a.get("health")) is not None and abs(number(a["health"]) - t["health"]) <= 5}
    if "enemy_side" in t:
        out["enemy_side"] = word(a.get("enemy_side")) in t["enemy_side"]
        n = number(a.get("enemy_steps"))
        out["enemy_steps"] = n is not None and abs(n - t["enemy_steps"]) <= max(1, t["enemy_steps"] / 10)
    if "route" in t:
        out["route"] = word(a.get("route")) in t["route"]["first"]
    return {k: int(v) for k, v in out.items()}


def last_json(reply, key="blocked"):
    for m in reversed(list(re.finditer(r"\{", reply or ""))):
        try:
            v, _ = json.JSONDecoder().raw_decode(reply[m.start():])
            if isinstance(v, dict) and key in v:
                return v
        except ValueError:
            pass
    return None


# ---- making the positions ----
def one_position(job):
    """Position number i: its own dungeons (seeds 1000 + 50i on), level 1 to 3, with an enemy in view when i is even."""
    game, out, i = job
    for seed in range(1000 + 50 * i, 1050 + 50 * i):
        rng = random.Random(seed)
        least, depth, g = rng.randint(5, 60), 1 + i // 2 % 3, Game(game, seed)
        on_level = 0
        for _ in range(600):
            card = g.card()
            if card["hp"] <= 0 or g.tick > 1500:
                break
            if card["asking"]:
                g.press("no")
                if g.card()["asking"]:
                    g.press("yes")
                continue
            on_level += card["depth"] == depth
            if on_level > least and any(t["kind"] == "enemy" for t in card["things"]) == (i % 2 == 0):
                name = f"{i:03d}"
                view = g.call(op="perceive", mode="blind", render=str((out / f"{name}.png").resolve()))["text"]
                g.close()
                return {"id": name, "seed": seed, "tick": g.tick, "text": view, "truth": truth(card, rng), "card": card}
            g.press(wander(card, rng, depth))
        g.close()
    raise SystemExit(f"no position {i}")


def make(game, out, first, n):
    out.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ProcessPoolExecutor() as pool:
        rows = list(pool.map(one_position, [(game, out, i) for i in range(first, first + n)]))
    (out / "positions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(len(rows), "positions,", sum("route" in r["truth"] for r in rows), "with a route question")


# ---- asking ----
def picture(path):
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()}}


def content(out, row, view):
    parts = [RULES] + ([SCREEN] if view != "text" else []) + (["The game as text:\n\n" + row["text"]] if view != "screenshot" else []) + [question(row["truth"])]
    return [{"type": "text", "text": "\n\n".join(parts)}] + ([picture(out / f"{row['id']}.png")] if view != "text" else [])


def answers_file(out, model):
    return out / ("answers-" + re.sub(r"[^\w.-]+", "_", model) + ".jsonl")


class Model:
    """A free model behind a chat endpoint. A failed request (rate limit, outage) is retried, never scored."""
    def __init__(self, provider, model, minutes, pace, reasoning=None):
        if provider == "openrouter" and not model.endswith(":free"):
            raise SystemExit("only free models: an OpenRouter id must end in :free")
        self.url, self.model, self.pace, self.stop = PROVIDERS[provider], model, pace, time.time() + 60 * minutes
        self.extra = {"reasoning_effort": reasoning} if reasoning else {}
        self.lock, self.next_at, self.failures = threading.Lock(), 0.0, collections.Counter()

    def complete(self, content):
        """The answer to one user message, or None when the time is up."""
        body = json.dumps({"model": self.model, "messages": [{"role": "user", "content": content}], "max_tokens": 16000, "temperature": 0, **self.extra}).encode()
        wait = 2
        while time.time() < self.stop:
            with self.lock:
                at = self.next_at = max(time.time(), self.next_at + self.pace)
            time.sleep(max(0, at - time.time()))
            try:
                req = urllib.request.Request(self.url, body, {"Content-Type": "application/json", "Authorization": "Bearer dummy"})
                t0 = time.time()
                r = json.load(urllib.request.urlopen(req, timeout=600))
                choice = r["choices"][0]
                if choice.get("finish_reason") == "error":
                    raise ValueError("provider error in the reply")
                return {"reply": choice["message"].get("content"), "finish": choice.get("finish_reason"), "model": r.get("model"),
                        "usage": {k: (r.get("usage") or {}).get(k) for k in ("prompt_tokens", "completion_tokens", "cost")}, "seconds": round(time.time() - t0, 1)}
            except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as e:
                said = e.read().decode(errors="replace") if hasattr(e, "read") else ""
                with self.lock:
                    self.failures[str(getattr(e, "code", type(e).__name__))] += 1
                if "per-day" in said:  # every request counts towards the day's allowance, failed ones too
                    self.stop = 0
                    print("the day's free requests are used up:", said[:300], flush=True)
                if getattr(e, "code", None) in (400, 401, 402, 403, 404):
                    self.stop = 0
                    raise
                asked = str((getattr(e, "headers", None) or {}).get("Retry-After", ""))
            time.sleep(max(wait, int(asked) if asked.isdigit() else 0) * random.uniform(1, 1.5))  # spread out, so that workers don't all come back at once
            wait = min(30, wait * 2)  # longer waits: a failed request uses up the day's allowance too

    def run(self, one, todo, workers, progress):
        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            jobs = [pool.submit(one, j) for j in todo]
            while concurrent.futures.wait(jobs, timeout=60).not_done:
                print(time.strftime("%H:%M"), progress(), "failed requests, retried:", dict(self.failures), flush=True)
            for j in jobs:
                j.result()
        print(progress(), "failed requests, retried:", dict(self.failures))


def ask(out, provider, model, workers, minutes, limit, pace, reasoning=None):
    ai, rows, path = Model(provider, model, minutes, pace, reasoning), load(out), answers_file(out, model)
    done = {(a["id"], a["view"]) for a in read(path)}
    todo = []
    for i, r in enumerate(rows[:limit]):  # the three views of a position run close together, in a changing order
        views = list(VIEWS)
        random.Random(i).shuffle(views)
        todo += [(r, v) for v in views if (r["id"], v) not in done]

    def one(job):
        row, view = job
        a = ai.complete(content(out, row, view))
        if a:
            with ai.lock, path.open("a") as f:
                f.write(json.dumps({"id": row["id"], "view": view, **a}) + "\n")

    ai.run(one, todo, workers, lambda: f"{len(read(path))} of {3 * len(rows[:limit])} answers;")


# ---- scoring ----
def read(path):
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


def load(out):
    return read(out / "positions.jsonl")


def interval(diffs, rng):
    means = sorted(sum(rng.choices(diffs, k=len(diffs))) / len(diffs) for _ in range(10000))
    return means[250], means[9749]


def report(out, model):
    rows, got = {r["id"]: r for r in load(out)}, collections.defaultdict(dict)
    usage = collections.defaultdict(list)
    unread = collections.Counter()
    for a in read(answers_file(out, model)):
        v = last_json(a["reply"])
        unread[a["view"]] += v is None
        got[a["id"]][a["view"]] = score(rows[a["id"]]["truth"], v)
        usage[a["view"]].append((a["usage"]["prompt_tokens"] or 0, a["usage"]["completion_tokens"] or 0))
    full = {i: g for i, g in got.items() if len(g) == 3}
    mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")
    total = {i: {v: 100 * mean(list(g[v].values())) for v in VIEWS} for i, g in full.items()}
    print(f"{model}: {len(full)} positions answered in all three views")
    print("| question | n | " + " | ".join(VIEWS) + " |\n|---|---|---|---|---|")
    for q in ("blocked", "enemy", "enemy_side", "enemy_steps", "health", "route"):
        has = [g for g in full.values() if q in g["text"]]
        print(f"| {q} | {len(has)} | " + " | ".join(f"{100 * mean([g[v][q] for g in has]):.0f}%" for v in VIEWS) + " |")
    print(f"| all, mean per position | {len(full)} | " + " | ".join(f"{mean([t[v] for t in total.values()]):.1f}%" for v in VIEWS) + " |")
    print("| replies without usable JSON (scored wrong) | | " + " | ".join(str(unread[v]) for v in VIEWS) + " |")
    print("| tokens in / out, mean | | " + " | ".join(f"{mean([u[0] for u in usage[v]]):.0f} / {mean([u[1] for u in usage[v]]):.0f}" for v in VIEWS) + " |")
    for a, b in (("text", "screenshot"), ("both", "text"), ("both", "screenshot")):
        d = [t[a] - t[b] for t in total.values()]
        lo, hi = interval(d, random.Random(0))
        print(f"{a} minus {b}: {mean(d):+.1f} points, 95% interval {lo:+.1f} to {hi:+.1f}")
        if (a, b) == ("text", "screenshot"):
            print(f"  pass mark (interval above -{MARGIN}): {'PASS' if lo > -MARGIN else 'FAIL'}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    m = s.add_parser("positions"); m.add_argument("game", type=pathlib.Path); m.add_argument("out", type=pathlib.Path); m.add_argument("--n", type=int, default=100); m.add_argument("--first", type=int, default=0, help="100 for the held-out set")
    q = s.add_parser("ask"); q.add_argument("out", type=pathlib.Path); q.add_argument("--provider", choices=PROVIDERS, required=True); q.add_argument("--model", required=True)
    q.add_argument("--workers", type=int, default=4); q.add_argument("--minutes", type=float, default=60); q.add_argument("--limit", type=int); q.add_argument("--pace", type=float, default=3.2, help="seconds between requests"); q.add_argument("--reasoning", choices=("none", "low", "medium", "high"))
    r = s.add_parser("score"); r.add_argument("out", type=pathlib.Path); r.add_argument("--model", required=True)
    a = p.parse_args()
    if a.cmd == "positions":
        make(a.game, a.out, a.first, a.n)
    elif a.cmd == "ask":
        ask(a.out, a.provider, a.model, a.workers, a.minutes, a.limit, a.pace, a.reasoning)
    else:
        report(a.out, a.model)
