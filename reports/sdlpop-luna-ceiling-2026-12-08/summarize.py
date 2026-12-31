#!/usr/bin/env python3
"""Per-run and per-arm summary of the Luna ceiling test (arms none/told). Exploratory; reads run dirs only.

usage: summarize.py --expect N --expect-per-arm K [--experiment NAME] [--runs DIR] [--workspace DIR] [--out summary.json]

Pit and guard inputs come from replaying inputs.jsonl through the adapter (as in
../sdlpop-move-checks-2026-12-07/player_moves.py), in a temporary copy of the game, with hashes checked.
"""
import argparse, itertools, json, os, re, shutil, statistics as st, sys, tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUTE = [5, 4, 6, 1, 22, 11, 18, 7, 13, 15, 16, 19, 21, 23]  # docs/sdlpop-level-map.md
ARMS = ["none", "told"]
FIRM = {"standing", "running", "stepping", "turning", "crouching"}
KINDS = ["strike", "parry", "move", "wait", "sword_away"]


def mann_whitney(a, b):
    """Exact two-sided permutation p of the rank sum, midranks for ties."""
    pool = sorted(a + b)
    rank = {v: pool.index(v) + (pool.count(v) + 1) / 2 for v in pool}
    ranks = [rank[v] for v in a + b]
    mean = len(a) * (len(pool) + 1) / 2
    seen = abs(sum(ranks[:len(a)]) - mean)
    dev = [abs(sum(c) - mean) >= seen - 1e-9 for c in itertools.combinations(ranks, len(a))]
    return sum(dev) / len(dev)


assert mann_whitney([1, 2, 3], [4, 5, 6]) == 0.1                          # 2 of 20 splits
assert mann_whitney([1, 1], [2, 2]) == 2 / 6                              # ties
assert mann_whitney([3, 3, 3], [3, 3, 3]) == 1.0
assert mann_whitney([1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11, 12]) == 2 / 924


def jl(path):
    return [json.loads(l) for l in open(path) if l.strip()]


def from_trace(run):
    ev = [e for e in jl(run / "trace.jsonl") if e.get("type") == "event"]
    sounds = {}
    for e in ev:
        if e["kind"] == "sound":
            sounds.setdefault(e["tick"], set()).add(e["data"]["name"])
    entered = {e["tick"] for e in ev if e["kind"] == "room_enter"}
    rooms, deaths, other_loss, room, guard, lowest, end, ticks = [], [], [], None, None, None, "no run_end", None
    landed = kills = taken = taken_hp = hurt_sounds = 0
    for e in ev:
        k, d, t = e["kind"], e.get("data") or {}, e["tick"]
        if k == "room_enter":
            room = d["room"]
            rooms.append(room)
        elif k == "level_start":
            guard = None
        elif k == "guard_enter":
            guard = d["hp"]  # baseline; also emitted after the appearance's own guard_hp_change
            lowest = d["hp"] if lowest is None else min(lowest, d["hp"])
        elif k == "guard_exit":
            guard = None
        elif k == "guard_hp_change":
            lowest = d["hp"] if lowest is None else min(lowest, d["hp"])
            if guard is not None:
                if t not in entered and d["hp"] < guard:  # same tick as room_enter = another guard's HP
                    landed += 1
                    kills += d["hp"] == 0
                guard = d["hp"]
        elif k == "hp_change" and d["delta"] < 0:
            if guard is not None and "kid_hurt" in sounds.get(t, ()):
                taken += 1
                taken_hp -= d["delta"]
            else:
                other_loss.append(dict(tick=t, room=room, delta=d["delta"], sounds=sorted(sounds.get(t, ()))))
        elif k == "death":
            deaths.append(dict(room=room, reason=d["reason"]))
        elif k == "run_end":
            end, ticks = d["reason"], t
    hurt_sounds = sum("guard_hurt" in s for s in sounds.values())
    onroute = [ROUTE.index(r) for r in rooms if r in ROUTE]
    return dict(ticks=ticks, rooms=rooms, furthest_room=ROUTE[max(onroute)], furthest_route_index=max(onroute) + 1,
                passed_room4=6 in rooms, deaths=len(deaths), death_list=deaths, strikes_landed=landed,
                guard_hurt_sounds=hurt_sounds, strikes_taken=taken, hp_taken_by_guard=taken_hp,
                other_hp_losses=other_loss, lowest_guard_hp=lowest, guard_kills=kills, end_reason=end)


def from_codex(run, arm):
    codex = run / "cycle/codex"
    steps, jumps, refused = 0, 0, Counter()
    for x in jl(codex / "codex.jsonl"):
        item = x.get("item") or {}
        if x["type"] != "item.completed" or item.get("type") != "mcp_tool_call" or item.get("tool") != "step":
            continue
        result = item.get("result") or {}
        env = result.get("_meta", {}).get("playtrace/envelope", {})
        text = "".join(c.get("text", "") for c in result.get("content") or [])
        jumps += bool(re.search(r"\bjump\b", str((item.get("arguments") or {}).get("action", ""))))
        steps += env.get("ran", 0) > 0
        m = re.match(r"error\[(\w+)\]", text)
        if m or item.get("error") or env.get("error"):
            refused[m[1] if m else (env.get("error") or {}).get("code", "mcp_error")] += 1
    rollouts = sorted(codex.glob("rollout-*.jsonl"))
    assert rollouts, f"{run.name}: no rollout"
    seen = any("Room 9 links" in p.read_text() for p in rollouts)
    assert seen == (arm == "told"), f"{run.name}: told guide visible={seen} in arm {arm}"
    models = {x["payload"].get("model") for p in rollouts for x in jl(p) if x["type"] == "turn_context"}
    assert models == {"gpt-6-luna"}, f"{run.name}: models {models}"
    resumes = codex / "resumes.txt"
    return dict(steps=steps, resumes=int(resumes.read_text()) if resumes.exists() else 0,
                refused=dict(refused), jump_attempts=jumps, told_guide_visible=seen, model="gpt-6-luna")


def replay(run, sim_cls, game):
    """Classify each input by the state just before it."""
    recs = jl(run / "inputs.jsonl")
    hashes = {h["tick"]: h["hash"] for h in jl(run / "hashes.jsonl")}
    sim = sim_cls(game)
    near, tick, checked, pit, was_pit, fell, out = Counter(), 0, 0, 0, False, False, False

    def look():
        t = sim.rq(op="perceive", mode="assisted")["text"]
        room = re.search(r"room (\d+)\.", t)
        me = re.search(r"Prince: column \d+ .*?row (\d+) .*?facing \w+, ([^,.]+)", t)
        if not (room and me):  # fallen out of the level
            return None
        alive = int(re.search(r"\[assisted\] x=.* alive=(-?\d+)", t)[1]) < 0
        sword = int(re.search(r"\[assisted\] x=.* sword=(\d+)", t)[1])
        g = re.search(r"\n(?:guard|fat guard|skeleton|shadow): (?:(\d+) columns? \w+|same column), same row", t)
        return int(room[1]), int(me[1]), me[2], alive, sword, int(g[1] or 0) if g else None

    def pit_exit(s):
        return s and s[3] and s[0] == 5 and s[1] < 2 and s[2] in FIRM

    for r in recs:
        s = look()
        buttons = r["buttons"]
        if was_pit and pit_exit(s):
            out, was_pit = True, False
        if s:
            room, row, _, alive, sword, cols = s
            if not alive:
                was_pit = False
            if room == 5 and row == 2 and alive:
                pit += 1
                fell = was_pit = True
            if alive and cols is not None and cols <= 4:
                near["sword_away" if sword != 2 else
                     "strike" if "shift" in buttons and not {"left", "right"} & set(buttons) else
                     "parry" if buttons == ["up"] else "wait" if not buttons else "move"] += 1
        sim.rq(op="step", buttons=buttons, frames=r["frames"])
        tick += r["frames"]
        if tick in hashes:
            assert sim.rq(op="state_hash")["hash"] == hashes[tick], f"{run.name}: replay differs at tick {tick}"
            checked += 1
    out = out or bool(was_pit and pit_exit(look()))
    sim.close()
    assert recs and checked, f"{run.name}: no input or no hash compared"
    return dict(inputs=len(recs), ticks_from_inputs=tick, hashes_matched=checked, near_guard={k: near[k] for k in KINDS},
                sword_drawn_inputs=sum(near[k] for k in KINDS[:4]), pit_inputs=pit, fell_in_pit=fell, got_out_of_pit=out)


def ratio(a, b):
    return round(a / b, 3) if b else None


def arm_stats(rs):
    total = lambda k: sum(r[k] for r in rs)

    def spread(k):
        v = [r[k] for r in rs]
        return dict(mean=round(st.mean(v), 2), median=st.median(v), range=[min(v), max(v)])

    drawn = total("sword_drawn_inputs")
    return dict(n=len(rs), furthest_route_index=spread("furthest_route_index"), passed_room4=total("passed_room4"),
                deaths=spread("deaths"), strikes_landed=spread("strikes_landed"), strikes_taken=spread("strikes_taken"),
                strike_inputs_per_sword_drawn_input=ratio(sum(r["near_guard"]["strike"] for r in rs), drawn),
                strikes_landed_per_sword_drawn_input=ratio(total("strikes_landed"), drawn),
                pit_share_of_inputs=ratio(total("pit_inputs"), total("inputs")),
                ended_at_budget=sum(r["end_reason"] == "step_budget" for r in rs))


def table(head, rows):
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for row in rows:
        print("| " + " | ".join("-" if c is None else str(c) for c in row) + " |")
    print()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--experiment", default="sdlpop-luna-ceiling-2026-12-08")
    ap.add_argument("--runs", type=Path, default=Path.home() / Path("dev/personal/playtrace-games/d050570/sdlpop/runs"))
    ap.add_argument("--workspace", type=Path, default=Path.home() / Path("dev/personal/playtrace-ws"))
    ap.add_argument("--expect", type=int, required=True)
    ap.add_argument("--expect-per-arm", type=int, required=True)
    ap.add_argument("--out", type=Path, default=HERE / "summary.json")
    a = ap.parse_args()

    pat = re.compile(r"-%s-(%s)-(\d{3})$" % (re.escape(a.experiment), "|".join(ARMS)))
    found = sorted((pat.search(p.name)[1], int(pat.search(p.name)[2]), p) for p in a.runs.iterdir() if pat.search(p.name))
    assert found and len(found) == a.expect, f"expected {a.expect} runs, found {len(found)}"
    assert len({f[:2] for f in found}) == len(found), "two run folders for one arm/index"
    for arm, n in Counter(f[0] for f in found).items():
        assert n == a.expect_per_arm, f"arm {arm}: expected {a.expect_per_arm}, found {n}"

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(HERE.parent / "sdlpop-move-checks-2026-12-07"))
    from search import Sim

    rows = []
    scratch = a.workspace / "experiments/sdlpop" / a.experiment / "scratch"
    with tempfile.TemporaryDirectory() as tmp:  # game copy + the adapter's throwaway HOMEs
        os.environ["TMPDIR"] = tmp
        game = shutil.copytree(a.runs.parent, Path(tmp) / "game", ignore=shutil.ignore_patterns("runs", ".git"))
        for arm, idx, run in found:
            r = dict(arm=arm, idx=idx, run_id=(run / "run.id").read_text().strip()[:8], dir=run.name)
            r.update(from_trace(run))
            r.update(from_codex(run, arm))
            r.update(replay(run, Sim, game))
            assert r["ticks"] in (None, r["ticks_from_inputs"]), f"{run.name}: run_end tick != sum of input frames"
            r["ticks"] = r.pop("ticks_from_inputs")
            # cross-check the step count against the relay's own projection, when it is still there
            same = [p for p in scratch.glob(f"{a.experiment}-{arm}-{idx:03d}.*/projection")
                    if (p / "inputs.jsonl").exists() and (p / "inputs.jsonl").read_bytes() == (run / "inputs.jsonl").read_bytes()]
            r["steps_cross_checked"] = bool(same)
            for p in same:
                assert len(jl(p / "steps.jsonl")) == r["steps"], f"{run.name}: step count differs from {p}/steps.jsonl"
            rows.append(r)

    def view(rs):
        arms = {arm: arm_stats([r for r in rs if r["arm"] == arm]) for arm in ARMS if any(r["arm"] == arm for r in rs)}
        compare = {}
        if len(arms) == 2:
            for k in ("furthest_route_index", "deaths", "strikes_landed"):
                values = {arm: [r[k] for r in rs if r["arm"] == arm] for arm in ARMS}
                compare[k] = dict(values, p_two_sided=round(mann_whitney(values["none"], values["told"]), 4))
        return dict(n_runs=len(rs), arms=arms, compare=compare)

    # the sealed analysis set leaves out a run that ended before its budget (the manifest's `exclude = ended_early`); the second view keeps it
    views = {"sealed set (a run that ended early is left out)": view([r for r in rows if r["end_reason"] == "step_budget"]),
             "all runs (check: the early-ended run kept)": view(rows)}
    a.out.write_text(json.dumps(dict(experiment=a.experiment, runs=rows, views=views), indent=1) + "\n")

    counts = lambda d: ", ".join(f"{k} {v}" for k, v in d.items()) or "0"
    yn = lambda b: "y" if b else "n"
    table(["arm", "#", "run", "steps", "ticks", "rooms", "furthest (idx)", "past r4", "deaths (room reason)", "end", "resumes"],
          [[r["arm"], r["idx"], r["run_id"], r["steps"], r["ticks"], ",".join(map(str, r["rooms"])),
            f"{r['furthest_room']} ({r['furthest_route_index']})", yn(r["passed_room4"]),
            f"{r['deaths']} (" + ", ".join(f"{n}x r{d[0]} {d[1]}" for d, n in
                                         Counter((x["room"], x["reason"]) for x in r["death_list"]).items()) + ")",
            r["end_reason"], r["resumes"]] for r in rows])
    table(["arm", "#", "landed", "taken (HP)", "other HP loss", "lowest guard HP", "kills", *KINDS, "inputs", "pit inputs",
           "fell in/got out", "refused", "jump", "guide seen"],
          [[r["arm"], r["idx"], r["strikes_landed"], f"{r['strikes_taken']} ({r['hp_taken_by_guard']})", len(r["other_hp_losses"]),
            r["lowest_guard_hp"], r["guard_kills"], *r["near_guard"].values(), r["inputs"], r["pit_inputs"],
            f"{yn(r['fell_in_pit'])}/{yn(r['got_out_of_pit'])}", counts(r["refused"]), r["jump_attempts"],
            yn(r["told_guide_visible"])] for r in rows])
    fmt = lambda v: f"{v['mean']} / {v['median']} / {v['range'][0]}-{v['range'][1]}" if isinstance(v, dict) else v
    print("Spreads are mean / median / range.\n")
    for name, v in views.items():
        arms, compare = v["arms"], v["compare"]
        print(f"### {name}: {v['n_runs']} runs\n")
        table(["measure", *arms], [[k, *[fmt(s[k]) for s in arms.values()]] for k in next(iter(arms.values()))])
        if compare:
            table(["measure", "none (per run)", "told (per run)", "exact Mann-Whitney p"],
                  [[k, c["none"], c["told"], c["p_two_sided"]] for k, c in compare.items()])
    print(f"models all gpt-6-luna; replay hashes matched: {sum(r['hashes_matched'] for r in rows)}; "
          f"step counts cross-checked with steps.jsonl: {sum(r['steps_cross_checked'] for r in rows)}/{len(rows)}; wrote {a.out}")


if __name__ == "__main__":
    main()
