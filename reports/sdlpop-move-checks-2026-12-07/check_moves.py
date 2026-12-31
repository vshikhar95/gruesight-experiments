#!/usr/bin/env python3
"""Replay fixtures.json through the real playtrace CLI and assert every expectation.

Usage: python3 check_moves.py [GAME_DIR] [PLAYTRACE_BINARY]
Defaults: the nearest parent's sibling `sdlpop`, and the nearest parent's target/release/playtrace.
The game is cloned into a temp folder first, so the game repo is never written to.
Each move runs three ways (its step lines, one `;` line, one act per input) and must give the same hash.
"""
import json, os, re, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def nearest(rel):
    return next((p / rel for p in HERE.parents if (p / rel).exists()), Path(rel))


def main():
    game = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else nearest("sdlpop/playtrace.toml").parent
    binary = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else nearest("target/release/playtrace")
    data = json.loads((HERE / "fixtures.json").read_text())
    fixtures = data["fixtures"]
    assert fixtures, "fixtures.json holds no fixtures"
    env = {k: v for k, v in os.environ.items() if k != "PLAYTRACE_WORKSPACE"}

    def sh(*args):
        r = subprocess.run([str(a) for a in args], capture_output=True, text=True, env=env)
        assert r.returncode == 0, f"{args}\n{r.stdout}{r.stderr}"
        return r.stdout

    with tempfile.TemporaryDirectory() as tmp:
        env["TMPDIR"] = tmp  # the adapter leaves one HOME folder behind per start; delete them with the rest
        clone = Path(tmp).resolve() / "sdlpop"
        sh("git", "clone", "-q", game, clone)
        sh("git", "-C", clone, "checkout", "-q", data["game_commit"])
        base = re.search(r"^run (.+)$", sh(binary, "new", clone, "--seed", "0", "--start", "2"), re.M)[1]

        def act(run, line):
            return sh(binary, "act", "--game", clone, run, line)

        def hash_of(run):
            tick, h = re.search(r"^hash (\d+) (\w+)$", act(run, "hash"), re.M).groups()
            return int(tick), h

        assert hash_of(base) == (0, data["tick0_hash"]), f"tick-0 state differs: {hash_of(base)}"

        def fork(name):
            out = clone.parent / name
            return re.search(r"^run (.+)$", sh(binary, "fork", base, "--at", "0", "--out", out), re.M)[1]

        checked = 0
        for f in fixtures:
            name, want = f["name"], f["expect"]
            run = fork(name)
            output = "".join(act(run, line) for line in f["steps"])
            look = act(run, "look")
            tick, h = hash_of(run)
            guard = re.search(r"^guard: .*HP (\d+)/", look, re.M)
            got = dict(
                room=int(re.search(r"^Level 2, room (\d+)\.", look, re.M)[1]),
                col=int(re.search(r"^Prince: column (\d+)", look, re.M)[1]),
                row=int(re.search(r"^Prince: .*?, row (\d+)", look, re.M)[1]),
                hp=int(re.search(r"Prince HP (\d+)/", look)[1]),
                guard_hp=int(guard[1]) if guard else None,
                tick=tick, hash=h)
            assert got == want, f"{name}: got {got}, want {want}"
            if name.startswith(("kill_guard", "reach_room_6")):
                assert 'guard_hp_change {"hp":0,' in output, f"{name}: the guard never reached HP 0"
            replay = sh(binary, "replay", "--game", clone, run)
            assert replay.startswith("ok: replayed"), f"{name}: {replay}"

            inputs = [i.strip() for line in f["steps"] for i in line.split(";")]
            joined, split = fork(name + "-joined"), fork(name + "-split")
            act(joined, "; ".join(inputs))
            for i in inputs:
                act(split, i)
            assert hash_of(joined) == hash_of(split) == (tick, h), f"{name}: splitting calls changed the result"
            checked += 1
            print(f"ok {name}: tick {tick} hash {h} (replay ok; joined and {len(inputs)} separate calls match)")

    assert checked == len(fixtures) > 0, f"checked {checked} of {len(fixtures)}"
    print(f"ok: {checked}/{len(fixtures)} moves verified through the playtrace CLI")


if __name__ == "__main__":
    main()
