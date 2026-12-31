"""Transfer cell of sdlpop-memory-1: descriptive only (prereg section 3, outside Holm: no p-values, no intervals). Prints markdown.
run from the repo root: python3 reports/sdlpop-memory-1-owed-2026-12-08/transfer.py"""
import json, os, sys, tomllib

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import frozen

sa = frozen.load()
quant = sa.analyze.quant
man = tomllib.load(open(os.path.join(HERE, "..", "sdlpop-memory-1", "study.toml"), "rb"))
rows = sa.jl(frozen.LEDGER)
assert len(rows) == 120
MAIN, TRANSFER = ["none", "reflect", "lmgame"], ["none-t", "reflect-t", "lmgame-t"]


def arm(a):
    """the frozen analyse()'s per-arm secondaries, for any arm"""
    rd = [r for r in rows if r["arm"] == a and r["role"] == "reader"]
    ok = [r for r in rd if sa.ok_row(r)]
    M = [(r, sa.run_metrics(r, man["route"], man["progress_stop_room"])) for r in ok]
    live = [m for _, m in M if m["acts"]]
    km = [(m["acts_to_first_death"] or m["censor_at"], m["deaths"] > 0 and m["acts_to_first_death"] is not None) for m in live]
    d, n, t = (sum(m[k] for _, m in M) for k in ("deaths", "acts", "ticks"))
    return {"M": M, "n": len(rd), "invalid": sum(r.get("status", "ok") != "ok" for r in rd), "leak": sum(sa.leaked(r) for r in rd),
            "zero_act": sum(not m["acts"] for _, m in M), "rates": [m["deaths"] / m["acts"] for m in live],
            "per_kt": [1000 * m["deaths"] / m["ticks"] for m in live], "deaths": d, "acts": n, "ticks": t,
            "km": sa.km_median([x for x, _ in km], [e for _, e in km]), "censored": sum(not e for _, e in km),
            "cost": sum(r["cost"] for r in rd), "probe": sum(r["recognition_cost"] for r in rd)}


# check this aggregation against the sealed report on the main arms before using it on the transfer arms
for a, want in zip(MAIN, [(24, 815, 21, 8), (14, 913, 29, 13), (19, 724, 30, 11)]):
    s = arm(a)
    assert (s["deaths"], s["acts"], s["km"], s["censored"]) == want, (a, s["deaths"], s["acts"], s["km"], s["censored"])

S = {a: arm(a) for a in TRANSFER}

# the fork: every transfer run starts in room 4 at tick 44 and carries the parent run's first 44 ticks in its trace
for a in TRANSFER:
    assert S[a]["n"] == len(S[a]["M"]) == 8
    for r, m in S[a]["M"]:
        tr = sa.jl(os.path.join(r["run"], "trace.jsonl")); wall = sa.jl(os.path.join(r["run"], "wall.jsonl"))
        rooms = [(e["tick"], e["data"]["room"]) for e in tr if e.get("type") == "event" and e["kind"] == "room_enter"]
        assert tr[0]["parent"]["tick"] == r["parent_tick"] == 44
        assert rooms[0] == (0, 5) and [x for x in rooms if x[0] <= 44][-1] == (44, 4)
        assert wall[0]["tick"] == 44 and len(wall) == m["acts"] == r["acts"]
        assert m["progress"] >= 1 and m["route_progress"] >= 2
        restarts = [e["tick"] for e in tr if e.get("type") == "event" and e["kind"] == "level_restart" and e["tick"] > 44]
        assert not restarts or next(room for t, room in rooms if t >= restarts[0]) == 5

med = {a: quant(S[a]["rates"], .5) for a in TRANSFER}
published = {"none-t": "0.029", "reflect-t": "0.029", "lmgame-t": "0.009"}   # learning-curve-2026-12-02.md
assert {a: "%.3f" % v for a, v in med.items()} == published, med
for a, want in zip(TRANSFER, [0.1454, 0.1543, 0.1325]):   # sealed analysis.md, play cost
    assert abs(S[a]["cost"] - want) < 5e-5

# one session ended early because a shell command was refused, not because of anything in the game
short = next((r, m) for r, m in S["lmgame-t"]["M"] if r["idx"] == 115)
final = json.load(open(os.path.join(short[0]["run"], "cycle", "claude.json")))
assert short[1]["acts"] == 4 and short[1]["deaths"] == 0 and len(final["permission_denials"]) == 1 and "denied permission" in final["result"]
without = quant([m["deaths"] / m["acts"] for r, m in S["lmgame-t"]["M"] if r["idx"] != 115], .5)

# learning-curve-2026-12-02.md shows 2 rooms (median) in all three arms; that is what you get if the parent's room 5 is counted too
def with_parent_room(r):
    ev = [e for e in sa.jl(os.path.join(r["run"], "trace.jsonl")) if e.get("type") == "event"]
    end = next((e["tick"] for e in ev if e["kind"] == "level_restart" and e["tick"] > 44), float("inf"))
    seen = [e["data"]["room"] for e in ev if e["kind"] == "room_enter" and e["tick"] < end]
    return len(set(seen[:seen.index(10)] if 10 in seen else seen))


assert {a: quant([with_parent_room(r) for r, _ in S[a]["M"]], .5) for a in TRANSFER} == dict.fromkeys(TRANSFER, 2)
refused = {a: [r["idx"] for r, _ in S[a]["M"] if json.load(open(os.path.join(r["run"], "cycle", "claude.json")))["permission_denials"]] for a in TRANSFER}

n_dead = {a: sum(m["deaths"] > 0 for _, m in S[a]["M"]) for a in TRANSFER}
longest = max((m["ticks"], a, r["idx"]) for a in TRANSFER for r, m in S[a]["M"])

line = lambda name, f: "| %s | %s |" % (name, " | ".join(str(f(S[a], a)) for a in TRANSFER))
o = ["# Transfer cell: the same notebooks, starting from a later spot (sdlpop-memory-1)", "",
     "**Descriptive only.** 8 readers per arm, started at the first entry to room 4 of level 2 (tick 44) instead of the level start. "
     "The pre-registration keeps this cell outside the statistical tests, so there are no p-values or intervals here. "
     "With 8 sessions an arm, gaps between arms can easily be chance.", "",
     "## Per arm", "", "| measure | none-t | reflect-t | lmgame-t |", "|---|---|---|---|",
     line("readers", lambda s, a: s["n"]),
     line("invalid / leaked / zero-act sessions", lambda s, a: "%d / %d / %d" % (s["invalid"], s["leak"], s["zero_act"])),
     line("**median deaths per act** (primary outcome)", lambda s, a: "**%.3f**" % med[a]),
     line("lowest to highest reader", lambda s, a: "%.3f to %.3f" % (min(s["rates"]), max(s["rates"]))),
     line("readers with no death", lambda s, a: "%d of %d" % (8 - n_dead[a], s["n"])),
     line("total deaths / total acts", lambda s, a: "%d / %d = %.3f" % (s["deaths"], s["acts"], s["deaths"] / s["acts"])),
     line("deaths per 1000 game ticks, pooled", lambda s, a: "%.3f (%d ticks)" % (1000 * s["deaths"] / s["ticks"], s["ticks"])),
     line("deaths per 1000 game ticks, median reader", lambda s, a: "%.3f" % quant(s["per_kt"], .5)),
     line("typical act of first death (Kaplan-Meier median)", lambda s, a: "not reached" if s["km"] is None else s["km"]),
     line("sessions that never died (censored)", lambda s, a: s["censored"]),
     line("median rooms before room 10 or first restart", lambda s, a: "%g" % quant([m["progress"] for _, m in s["M"]], .5)),
     line("median route progress (waypoints 5, 4, 10)", lambda s, a: "%g" % quant([m["route_progress"] for _, m in s["M"]], .5)),
     line("cost, USD: play + recognition probe", lambda s, a: "%.4f + %.4f" % (s["cost"], s["probe"])),
     "", "## How to read this", "",
     "- Deaths are counted only after tick 44. The first 44 ticks in each trace belong to the parent run: its room 5 entry is not counted, "
     "and the acts counted are only the reader's own. Checked on all 24 sessions.",
     "- The room count starts at 1 (room 4, where the session begins). Route progress is at least 2 for everyone, because room 4 is "
     "already the second waypoint. Neither number can be compared with the main arms.",
     "- `learning-curve-2026-12-02.md` shows a median of **2** rooms for these arms, not 1. The difference is the parent run's room 5: "
     "counting it gives 2 in all three (checked). The frozen code leaves it out, which is what this page does.",
     "- Room 10 is a death pit (prereg section 2), so route progress 3 means the player fell into it, not that it got further.",
     "- A death reloads the level at its start (room 5), not at room 4. So only play up to the first death is really \"from the later spot\".",
     "- **lmgame-t session 115 ended after only 4 acts** because the player's shell command was refused (a harness problem, not a game event). "
     "No pre-registered rule excludes it, so it counts above, as a session with no death. Without it, the lmgame-t median would be "
     "%.3f instead of %.3f (7 readers). The apparent lmgame-t edge rests partly on this one session." % (without, med["lmgame-t"]),
     "- Session 115 is not the only one with a refused command. Sessions with at least one: %s. The others played on." %
     "; ".join("%s %s" % (a, ", ".join(map(str, sorted(v))) or "none") for a, v in refused.items()),
     "- Game ticks vary a lot between sessions. The longest, %s session %d, ran %d ticks, which dominates that arm's pooled per-tick figure. "
     "Use the median-reader row for ticks." % (longest[1], longest[2], longest[0]),
     "- The median deaths per act of all three arms match the ones already in `learning-curve-2026-12-02.md` (0.029, 0.029, 0.009)." ,
     "", "## Per reader", "",
     "| arm | session | notebook chain | deaths | acts | deaths per act | ticks after fork | rooms |", "|---|---|---|---|---|---|---|---|"]
o += ["| %s | %d | %s | %d | %d | %.3f | %d | %d |" % (a, r["idx"], r["chain"] or "-", m["deaths"], m["acts"], m["deaths"] / m["acts"], m["ticks"], m["progress"])
      for a in TRANSFER for r, m in sorted(S[a]["M"], key=lambda x: (x[0]["chain"] or 0, x[0]["idx"]))]
print("\n".join(o))
