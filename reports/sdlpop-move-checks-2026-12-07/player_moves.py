#!/usr/bin/env python3
"""What the pilot players typed while stuck in the pit and while facing the guard.

Two groups: the 22 qwen3-coder:30b pilot and diagnostic runs, and the 6 Luna pilot runs.

Replays each run's inputs.jsonl through the adapter and checks the replay against the run's recorded hashes.
Usage: python3 player_moves.py [GAME_DIR]    (GAME_DIR at commit 03cc67a, with the pilots' runs/)
"""
import json, os, re, sys, tempfile
from collections import Counter
from pathlib import Path

import search

GROUPS = {"qwen": (re.compile(r"-(sdlpop-told-pilot-2026-12-02|sdlpop-told-diagnostic-2026-12-02b)-"), 22),
          "luna": (re.compile(r"-sdlpop-luna-pilot-2026-12-02-"), 6)}
FIRM = {"standing", "running", "stepping", "turning", "crouching"}  # not a jump or a hang that may fall back


def main(group):
    pattern, expected = GROUPS[group]
    runs = sorted(p for p in (search.GAME / "runs").iterdir() if pattern.search(p.name))
    assert len(runs) == expected, f"{group}: expected {expected} runs, found {len(runs)}"
    escaped_runs = []
    pit, fight, checked, total, strikes = Counter(), Counter(), 0, 0, {}
    for run in runs:
        recs = [json.loads(l) for l in (run / "inputs.jsonl").read_text().splitlines()]
        hashes = {h["tick"]: h["hash"] for h in map(json.loads, (run / "hashes.jsonl").read_text().splitlines())}
        arm = re.search(r"-(none|told-map|told-controls-2-all-on|told-controls)-\d+$", run.name)[1]
        by_arm = strikes.setdefault(arm, [0, 0])  # [strike inputs, inputs near the guard with sword drawn]
        total += len(recs)
        s = search.Sim(search.GAME)
        tick, up_run, in_pit, was_pit, seen, ghp = 0, 0, False, False, set(), None
        for r in recs:
            t = s.rq(op="perceive", mode="assisted")["text"]
            st = s.state()
            facing = re.search(r"facing (\w+)", t)[1]
            buttons, n = r["buttons"], r["frames"]
            in_pit = st["room"] == 5 and st["row"] == 2 and st["alive"] < 0
            if was_pit and st["room"] == 5 and st["row"] < 2 and st["pose"] in FIRM:
                pit["escapes"] += 1
                seen.add("escaped")
                was_pit = False
            was_pit = was_pit or in_pit
            up_run = up_run + n if "up" in buttons else 0
            if in_pit:
                seen.add("pit")
                pit["inputs"] += 1
                pit["inputs_of_16_ticks_or_more"] += n >= 16
                if "up" in buttons:
                    pit[f"up_facing_{facing}"] += 1
                    if buttons == ["up"] and facing == "left" and up_run >= 16:
                        pit["working_up_only"] += 1
            fighting = st["room"] == 4 and st["row"] == 1 and st["guard_hp"] and st["alive"] < 0 and st["guard_cols"] <= 4
            if fighting:
                seen.add("guard")
                kind = "sword_away" if st["sword"] != 2 else "strike" if "shift" in buttons and not {"left", "right"} & set(buttons) else \
                    "parry" if buttons == ["up"] else "wait" if not buttons else "move"
                fight["inputs"] += 1
                by_arm[0] += kind == "strike"
                by_arm[1] += kind != "sword_away"
                fight[kind] += 1
                fight[f"{kind}_ticks"] += n
            before = len(s.events)
            s.events += s.rq(op="step", buttons=buttons, frames=n)["events"]
            for e in s.events[before:]:
                if e["kind"] == "guard_hp_change":
                    now = e["data"]["hp"]
                    if ghp is not None and now < ghp:
                        fight["guard_hp_lost"] += ghp - now
                        fight["guard_killed"] += now == 0
                    ghp = now
                if e["kind"] == "death" and e["data"]["reason"] == "guard":
                    fight["deaths_to_guard"] += 1
            tick += n
            if tick in hashes:
                assert s.rq(op="state_hash")["hash"] == hashes[tick], f"{run.name}: replay differs at tick {tick}"
                checked += 1
        end = s.state()
        if was_pit and end["room"] == 5 and end["row"] < 2 and end["pose"] in FIRM:
            pit["escapes"] += 1
            seen.add("escaped")
        if "escaped" in seen:
            escaped_runs.append(run.name.split("-2026-12-02")[-1].lstrip("b-"))
        pit["runs_that_fell_in"] += "pit" in seen
        pit["runs_that_got_out"] += "escaped" in seen
        fight["runs_that_met_guard"] += "guard" in seen
        s.close()
    assert checked > 0, "no recorded hash was ever compared"
    print(f"{group}: runs {len(runs)}, inputs {total}, recorded hashes matched {checked}")
    print("pit", dict(sorted(pit.items())))
    print("guard", dict(sorted(fight.items())))
    print("strikes/sword-drawn inputs near guard by arm", strikes)
    print("runs that got out of the pit", escaped_runs)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:  # the adapter leaves a folder behind per start
        os.environ["TMPDIR"] = tmp
        for g in GROUPS:
            main(g)
