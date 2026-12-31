"""Toy playtrace adapter for integration tests. Deterministic; one tick at a time."""
import argparse, hashlib, json, os, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("--extra-buttons", action="store_true")  # also declares up, down, start, pause, confirm
ap.add_argument("--zero-frames-steps", action="store_true")  # treats `frames: 0` as 1 (a do-while loop)
ap.add_argument("--close-stdout-on-zero", action="store_true")  # on `frames: 0`, close stdout but do not exit
ap.add_argument("--crash-at", type=int)
ap.add_argument("--hang-quit-after", type=int)  # never answer `quit` once the tick is at least this
ap.add_argument("--hang-at", type=int)  # wedge (sleep, and start a sleeping child) when stepping to this tick
ap.add_argument("--step-delay-ms", type=int, default=0)  # sleep this long at the start of every step op
ap.add_argument("--pid-file")  # write this process's pid here (and, under --hang-at, the child's to <file>.child)
ap.add_argument("--linger", action="store_true")  # stay alive after stdin closes (an orphaned adapter)
ap.add_argument("--error-at", type=int)
ap.add_argument("--bad-kind-at", type=int)
ap.add_argument("--reserved-kind", action="store_true")
ap.add_argument("--bad-std-at", type=int)
ap.add_argument("--nondet-at", type=int)  # state differs per process from this tick
ap.add_argument("--string-tick-at", type=int)  # step answers its tick as a string from this tick
# perceive bumps a camera kept outside the hashed state; later steps read it (observation impure)
ap.add_argument("--perceive-cam", action="store_true")
# pressing left+jump together spawns an entity whose id comes from the process id (process-dependent)
ap.add_argument("--pid-ids", action="store_true")
ap.add_argument("--paged-choice", action="store_true")  # start "pages": a choice is offered after page 2
ap.add_argument("--flights", action="store_true")  # declare and emit the experimental takeoff/apex/land events
ap.add_argument("--noisy", action="store_true")  # logs a line to stderr at start
ap.add_argument("--rooms", action="store_true")  # scene events also carry level and room
ap.add_argument("--told", action="store_true")  # a `told:` hint and a perception line whose rule is `told:`
ap.add_argument("--told-place", action="store_true")  # the opening scene's place carries a told string
ap.add_argument("--bad-told", action="store_true")  # near-miss told tags: `Told: ` hint and a ` told:` rule
ap.add_argument("--dialogue-ui", action="store_true")  # start "pages": perceive reports ui.dialogue while the pages play
for _f in ("teleport-at", "vanish-at", "grow-at"):
    ap.add_argument("--" + _f, type=int)
for _f in ("pop-in", "overlap", "low-contrast", "target-offscreen", "banner-stays", "claim",
           "orphan-item", "silent-music", "inert-challenge", "hud-word", "key-prompt", "panels",
           "spawn-feature", "from-hatch", "from-left", "sfx", "silent-sfx", "authored-hint", "restated", "no-lines"):
    ap.add_argument("--" + _f, action="store_true")
args = ap.parse_args()
if args.pid_file:
    with open(args.pid_file, "w") as _f:
        _f.write(str(os.getpid()))
if args.noisy:
    sys.stderr.write("NOISE from the adapter\n"); sys.stderr.flush()
FLAGS = ("teleport_at", "vanish_at", "grow_at", "pop_in", "overlap", "low_contrast", "target_offscreen",
         "banner_stays", "claim", "orphan_item", "silent_music", "inert_challenge", "hud_word", "key_prompt", "panels",
         "spawn_feature", "from_hatch", "from_left", "sfx", "silent_sfx", "authored_hint", "restated", "no_lines")

KINDS = [
    {"kind": "coin", "description": "player picked up a coin", "fields": {"at": "coin x position"}},
    {"kind": "jump", "description": "player left the ground", "fields": {}},
]
for _k, _std, _f in [
    ("area", "scene", {"place": "where", "time": "time of day (optional)"}),
    ("npc_in", "actor_enter", {"actor": "who", "from": "where from (optional)"}),
    ("npc_out", "actor_exit", {"actor": "who", "to": "where to (optional)"}),
    ("say", "dialogue_line", {"speaker": "who", "line": "what is said"}),
    ("pick", "choice", {"options": "choices offered", "picked": "choice made", "consequence": "result (optional)"}),
    ("aim", "objective", {"text": "objective text"}),
    ("try", "attempt", {"challenge": "challenge name"}),
    ("fall", "fail", {"challenge": "challenge name (optional)", "reason": "why (optional)"}),
    ("again", "retry", {"reason": "why (optional)"}),
    ("cleared", "success", {"challenge": "challenge name"}),
    ("tune", "music_cue", {"track": "track name", "action": "start or stop"}),
    ("bleep", "sfx", {"name": "sound name", "source": "file (optional)"}),
]:
    KINDS.append({"kind": _k, "description": f"story: {_k}", "fields": _f, "standard": _std})
if args.reserved_kind:
    KINDS.append({"kind": "run_end", "description": "x", "fields": {}})
if args.flights:  # experimental: no standard mapping
    KINDS += [{"kind": "takeoff", "description": "left the ground", "fields": {"flight": "id", "x": "tenths", "y": "tenths", "cause": "jump|fall|other"}},
              {"kind": "apex", "description": "highest point", "fields": {"flight": "id", "x": "tenths", "y": "tenths", "at_tick": "tick"}},
              {"kind": "land", "description": "supported again", "fields": {"flight": "id", "x": "tenths", "y": "tenths"}}]
HELLO = {"protocol": "playtrace/0", "game": "mock", "game_version": "1", "tick_rate": 60,
         "screen": {"w": 320, "h": 180}, "buttons": ["left", "right", "jump"] + (["up", "down", "start", "pause", "confirm"] if args.extra_buttons else []),
         "event_kinds": KINDS, "capabilities": ["layout", "blind", "assisted", "state_dump"],
         "starts": ["level1", "level2", "story", "story0", "pages"], "continuous_starts": ["level1"],
         "settings": {"speed": 2}, "hints": ["the hero moves 2 px per frame while right is held"] + (["told: the hero jumps 15 units high"] if args.told else []) + (["Told: the hero is quick"] if args.bad_told else [])}

S = None  # sim state dict, set by reset
FL = None  # flight detector state (--flights); reset with the game, deliberately outside the hashed state: the mock replays from reset
CAM = 0  # --perceive-cam: deliberately not part of S


class Err(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def need_state():
    if S is None:
        raise Err("bad_request", "reset first")


def box():
    return {"x": S["x"], "y": 164 - S["y"], "w": 8, "h": 16}


def guard_present():
    return bool(S.get("g_in") and not S.get("g_out"))


def guard_vanished():
    v = S["flags"]["vanish_at"]
    return v is not None and S["tick"] >= v


def guard_box():
    h = 32 if (S["flags"]["grow_at"] is not None and S["tick"] >= S["flags"]["grow_at"]) else 16
    return {"x": S["g_x"], "y": 164 - (h - 16), "w": 8, "h": h}


def reset(req):
    global S
    start = req.get("start")
    if start not in ("level1", "level2", "story", "story0", "pages"):
        raise Err("bad_request", f"unknown start {start!r}")
    seed = req.get("seed", 0)
    global FL
    FL = {"air": False, "id": 0, "gx": 0, "gy": 85, "best": 0, "bt": 0, "bx": 0, "sent": True}
    l1 = start in ("level1", "story", "story0")
    S = {"tick": 0, "x": 0 if l1 else 100, "y": 0, "vy": 0, "prev_held": [],
         "coins": [20 + seed % 5, 40, 60] if l1 else [120, 140], "collected": [],
         "speed": (req.get("settings") or {}).get("speed", 2),
         "flags": {k: getattr(args, k) for k in FLAGS}}
    if start == "pages":  # three dialogue pages, advanced by a fresh jump press; then "Control returns"
        S.update(page=0, next_at=8)
    if start in ("story", "story0"):
        S.update(story=True, g_in=False, g_out=False, g_x=0, music_t0=None, banner=False, tried=False, cleared=False, opened=False, done=False)
    if start == "story0":  # the opening scene, music and goal come with reset, at tick 0
        S.update(opened=True, music_t0=0)
        opening = [
            area_event(0, "MARKET STREET", time="MORNING"),
            {"tick": 0, "kind": "tune", "span": "story", "data": {"track": "street", "action": "start"}},
            {"tick": 0, "kind": "aim", "span": "story", "data": {"text": "Reach the gate"}}]
        if args.bad_kind_at == 0:
            opening.append({"tick": 0, "kind": "bogus", "data": {}})
        return {"tick": 0, "events": opening}
    return {"tick": 0}


def area_event(t, place, **data):
    e = {"tick": t, "kind": "area", "span": "story", "data": {"place": place, **data}}
    if args.rooms:
        e["data"].update(level=1, room=1 if place.startswith("MARKET") else 2)
    if args.authored_hint:  # the place names are the adapter author's, not the game's
        e["sources"] = {"place": "authored"}
    return e


def story(t, events, jumped):
    def ev(kind, **data):
        if kind == "area":
            return events.append(area_event(t, **data))
        events.append({"tick": t, "kind": kind, "span": "story", "data": data})
    F = S["flags"]
    if S["g_in"] and not S["g_out"] and not F["pop_in"]:
        S["g_x"] = max(50, S["g_x"] - 4)
    if F["banner_stays"] and t >= 5:
        S["banner"] = True
    if F["inert_challenge"] and t in (5, 15):
        ev("try" if t == 5 else "cleared", challenge="song")
    if not S["opened"]:
        S["opened"] = True
        S["music_t0"] = t
        ev("area", place="MARKET STREET told: the wall is at 40" if args.told_place else "MARKET STREET", time="MORNING")
        ev("tune", track="street", action="start")
        ev("aim", text="Reach the gate")
    if not S["g_in"] and S["x"] >= 20:
        S["g_in"] = True
        S["g_x"] = 150 if F["pop_in"] else 320 - 8
        ev("npc_in", actor="Guard", **{"from": "the ceiling hatch" if F["from_hatch"] else "left edge" if F["from_left"] else "right edge"})
        ev("say", speaker="Guard", line="Two guards watch this gate." if F["claim"] else "Halt! Who goes there?")
    if jumped and not S["tried"]:
        S["tried"] = True
        ev("try", challenge="wall")
    if not S["cleared"] and S["x"] >= 40:
        if S["y"] == 0:
            ev("fall", challenge="wall", reason="ran into the wall")
            ev("again", reason="back to the checkpoint")
            S["x"] = 30
        else:
            S["cleared"] = True
            ev("cleared", challenge="wall")
    if S["cleared"] and not S["done"] and S["x"] >= 60:
        S["done"] = True
        S["g_out"] = True
        ev("pick", options=["bribe", "talk"], picked="talk", consequence="the guard lets you pass")
        ev("npc_out", actor="Guard", to="the gate")
        ev("tune", track="street", action="stop")
        S["music_t0"] = None
        ev("area", place="THE GATE")


def detect(t, events):
    """Per tick after the move: land, takeoff, apex (in that order). Positions: tenths, y down."""
    if not args.flights:
        return
    sup = S["y"] == 0
    lands, takes, apexes = [], [], []
    if FL["air"] and sup:
        if not FL["sent"]:
            apexes.append({"tick": t, "kind": "apex", "data": {"flight": FL["id"], "x": FL["bx"], "y": 85 - FL["best"], "at_tick": FL["bt"]}})
        lands.append({"tick": t, "kind": "land", "data": {"flight": FL["id"], "x": S["x"], "y": 85}})
        FL["air"] = False
    if not FL["air"] and not sup:
        FL.update(air=True, id=FL["id"] + 1, best=S["y"], bt=t, bx=S["x"], sent=False)
        takes.append({"tick": t, "kind": "takeoff", "data": {"flight": FL["id"], "x": FL["gx"], "y": FL["gy"], "cause": "jump"}})
    elif FL["air"]:
        if S["y"] >= FL["best"]:
            FL.update(best=S["y"], bt=t, bx=S["x"])
        elif not FL["sent"]:
            apexes.append({"tick": t, "kind": "apex", "data": {"flight": FL["id"], "x": FL["bx"], "y": 85 - FL["best"], "at_tick": FL["bt"]}})
            FL["sent"] = True
    if sup:
        FL.update(gx=S["x"], gy=85)
    events.extend(lands + takes + apexes)


def step(req):
    need_state()
    if args.step_delay_ms:
        time.sleep(args.step_delay_ms / 1000)
    frames, buttons = req.get("frames"), req.get("buttons", [])
    if args.zero_frames_steps and frames == 0:
        frames = 1
    if args.close_stdout_on_zero and frames == 0:
        os.close(1)
        time.sleep(20)
        os._exit(0)
    if type(frames) is not int or frames < 1:
        raise Err("bad_request", "frames must be an int >= 1")
    events = []
    for _ in range(frames):
        S["tick"] += 1
        t = S["tick"]
        if t == args.crash_at:
            sys.exit(3)
        if t == args.hang_at:
            child = subprocess.Popen(["sleep", "300"])  # in the adapter's process group, like a game it started
            if args.pid_file:
                with open(args.pid_file + ".child", "w") as _f:
                    _f.write(str(child.pid))
            time.sleep(3600)
        if t == args.error_at:
            raise Err("internal", f"boom at tick {t}")
        held = set(buttons)
        if "right" in held:
            S["x"] += S["speed"] + (CAM if args.perceive_cam else 0)
        if args.pid_ids and {"left", "jump"} <= held and "ents" not in S:
            S["ents"] = [{"id": f"e{os.getpid()}", "kind": "spawn"}]
        if "left" in held:
            S["x"] -= S["speed"]
        if "jump" in held and "jump" not in S["prev_held"] and S["y"] == 0:
            S["vy"] = 5
            events.append({"tick": t, "kind": "jump", "data": {}})
            if S.get("story") and S["flags"]["sfx"]:
                S["sfx_t"] = t
                events.append({"tick": t, "kind": "bleep", "data": {"name": "jump", "source": "jump.wav"}})
        if t == S["flags"]["teleport_at"]:
            S["x"] += 500
        S["y"] = max(0, S["y"] + S["vy"])
        S["vy"] = S["vy"] - 1 if S["y"] > 0 else 0
        detect(t, events)
        for c in S["coins"]:
            if c not in S["collected"] and S["x"] >= c:
                S["collected"].append(c)
                events.append({"tick": t, "kind": "coin", "span": "level", "data": {"at": c}})
        if S.get("story"):
            story(t, events, "jump" in [e["kind"] for e in events if e["tick"] == t])
        if t == args.bad_kind_at:
            events.append({"tick": t, "kind": "bogus", "data": {}})
        if t == args.bad_std_at:
            events.append({"tick": t, "kind": "area", "data": {"oops": 1}})
        if "page" in S:  # a page shows TYPING frames after it was asked for; presses while typing do nothing
            press = "jump" in held and "jump" not in S["prev_held"]
            if S["next_at"] is not None and t >= S["next_at"]:
                S["next_at"], S["page"] = None, S["page"] + 1
                if args.paged_choice and S["page"] == 3:
                    events.append({"tick": t, "kind": "pick", "data": {"options": ["a", "b"], "picked": "a"}})
                else:
                    events.append({"tick": t, "kind": "say", "data": {"speaker": "Guard", "line": f"page text {S['page']}", "page": S["page"], "pages": 3}})
            elif press and S["next_at"] is None and S["page"] >= 1:
                if S["page"] >= 3:
                    S["page"] = 4
                    events.append({"tick": t, "kind": "aim", "data": {"text": "Control returns"}})
                else:
                    S["next_at"] = t + 8
        S["prev_held"] = sorted(held)
        if args.nondet_at is not None and t >= args.nondet_at:
            S["pid"] = os.getpid()
    tick = S["tick"]
    if args.string_tick_at is not None and tick >= args.string_tick_at:
        tick = str(tick)
    return {"tick": tick, "events": events}


def perceive(req):
    global CAM
    need_state()
    if args.perceive_cam:
        CAM += 1
    mode = req.get("mode")
    if mode not in ("blind", "assisted"):
        raise Err("bad_request", "bad mode")
    ahead = len([c for c in S["coins"] if c not in S["collected"]])
    status = f"You stand at x={S['x']}. Coins ahead: {ahead}."
    if mode == "assisted":
        status += f" y={S['y']} vy={S['vy']} collected={S['collected']}"
    lines = [{"source": "derived", "text": status, "rule": "x = player.x; coins ahead = coins not yet collected"}]
    if S.get("story") and S.get("opened"):
        lines.append({"source": "game", "text": "Reach the gate"})  # the HUD objective, as drawn
    if guard_present():
        d = S["g_x"] - S["x"]
        lines.append({"source": "derived", "text": f"The guard is {abs(d)} px {'right' if d > 0 else 'left'} of you.",
                      "rule": "distance = |x_guard - x_player|"})
    if args.told:
        lines.append({"source": "derived", "text": "Ledge reach: about 1.5 tiles.", "rule": "told: from the jump constants"})
    if args.bad_told:
        lines.append({"source": "derived", "text": "Ledge reach: about 2 tiles.", "rule": " told: from constants"})
    if args.restated:
        lines.append({"source": "game", "text": "Gold: 12"})  # drawn nowhere
    if args.authored_hint:
        lines.append({"source": "authored", "text": "Hint: the gate is to the east."})
    out = {"tick": S["tick"], "t_ms": S["tick"] * 1000 / 60, "mode": mode, "text": "\n".join(l["text"] for l in lines)}
    if not args.no_lines:
        out["lines"] = lines
    ents = [{"id": "player", "kind": "player", "name": "Hero", "source": "game",
             "world": {"x": S["x"], "y": S["y"], "w": 8, "h": 16}, "screen": box(),
             "drawn": True, "scale": 1, "facing": "right", "state": "idle"}]
    if guard_present():
        gb, drawn = guard_box(), not guard_vanished()
        shown = {**gb, "x": gb["x"] + 40} if args.restated else gb  # claims game provenance but is not what is drawn
        g = {"id": "guard", "kind": "npc", "name": "Guard", "source": "game", "world": gb, "screen": shown if drawn else None,
             "drawn": drawn, "scale": 1, "facing": "left", "state": "idle", "story_active": True}
        if args.authored_hint:
            g["sources"] = {"name": "authored", "screen": "game"}
        ents.append(g)
    if args.no_lines:
        for e in ents:
            e.pop("source", None)
            e.pop("sources", None)
    out["entities"] = ents
    if args.dialogue_ui and "page" in S and S["page"] < 4:
        out["ui"] = {"prompts": [], "choices": [], "dialogue": {"speaker": "Guard", "line": f"page {S['page']}", "page": max(S["page"], 1), "pages": 3}}
    if mode == "assisted":
        F = S["flags"]
        prompts = (["Watch out!"] if S.get("banner") else []) + (["Press X"] if F["overlap"] and S.get("story") else [])
        prompts += ["UP / DOWN"] if F["key_prompt"] and S.get("opened") else []
        goal = "Optional: reach the gate" if F["hud_word"] else "Reach the gate"
        out["ui"] = {**out.get("ui", {}), "objective": goal if S.get("opened") else "collect the coins",
                     "prompts": prompts, "choices": []}
        if not args.no_lines:
            out["ui"]["sources"] = {"objective": "game", "prompts": "game"}
        if S.get("opened"):
            if F["target_offscreen"]:
                out["ui"]["objective_target"] = "gate-key"
            elif guard_present():
                out["ui"]["objective_target"] = "guard"
        out["sounds"] = []
        if S.get("music_t0") is not None and not F["silent_music"]:
            out["sounds"].append({"id": "music:street", "kind": "music", "source": "street.wav",
                                  "position_s": (S["tick"] - S["music_t0"]) / 60, "gain": 1})
        if S.get("sfx_t") == S["tick"] and not F["silent_sfx"]:
            out["sounds"].append({"id": "sfx:jump", "kind": "sfx", "source": "jump.wav", "position_s": 0, "gain": 1})
        out["admissible"] = ["right", "left", "jump"]
    return out


def state_hash(req):
    need_state()
    return {"tick": S["tick"], "hash": hashlib.sha256(json.dumps(S, sort_keys=True, indent=0).encode()).hexdigest()}


def state_dump(req):
    need_state()
    return {"tick": S["tick"], "dump": json.dumps(S, sort_keys=True, indent=0)}


def layout(req):
    need_state()
    F = S["flags"]
    def item(id, kind, box, z, **kw):
        return {"id": id, "kind": kind, "box": box, "scale": 1, "z": z, "alpha": 1, **kw}
    def text(id, kind, txt, box, z, fg=(1, 1, 1), bg=(0, 0, 0, 0.8), **kw):
        return item(id, kind, box, z, text=txt, font_size=8, fg=list(fg), bg=list(bg), **kw)
    items = [item("bg", "scenery", {"x": 0, "y": 0, "w": 320, "h": 180}, 0, feature="background", collidable=False),
             item("door:gate", "scenery", {"x": 300, "y": 148, "w": 16, "h": 32}, 1, feature="door", collidable=False),
             item("player", "sprite", box(), 5, entity="player")]
    if F["spawn_feature"]:
        items.append(item("spawn:ceiling", "scenery", {"x": 146, "y": 150, "w": 24, "h": 40}, 1, feature="spawn", collidable=False))
    if guard_present() and not guard_vanished():
        gb = guard_box()
        items.append(item("guard", "sprite", gb, 5, entity="guard"))
        lb = {"x": min(gb["x"] - 8, 296), "y": gb["y"] - 12, "w": 24, "h": 8}
        lo = (0.5, 0.5, 0.5) if F["low_contrast"] else (1, 1, 1)
        lbg = (0.45, 0.45, 0.45) if F["low_contrast"] else (0, 0, 0, 0.8)
        items.append(text("label:guard", "label", "Guard", lb, 10, fg=lo, bg=lbg, entity="guard"))
        if F["overlap"]:
            items.append(text("label:extra", "label", "Hi", {**lb, "x": lb["x"] + 2, "y": lb["y"] + 2}, 11))
    if S.get("story") and S["opened"]:
        items.append(text("hud:objective", "panel", "Optional: reach the gate" if F["hud_word"] else "Reach the gate", {"x": 4, "y": 4, "w": 120, "h": 12}, 20,
                          bg=(0.1, 0.1, 0.1)))
    if S.get("story") and S["opened"]:
        if F["key_prompt"]:
            items.append(text("prompt:keys", "prompt", "UP / DOWN", {"x": 200, "y": 30, "w": 40, "h": 10}, 20))
        if F["panels"]:
            for n, c in enumerate("abc"):
                items.append(text("hud:" + c, "panel", "Panel " + c, {"x": 130 + n * 50, "y": 4, "w": 40, "h": 12}, 20))
    if S.get("banner"):
        items.append(text("msg:banner", "prompt", "Watch out!", {"x": 100, "y": 20, "w": 80, "h": 10}, 20))
    if F["overlap"] and S.get("story"):
        pb = box()
        items.append(text("prompt:help", "prompt", "Press X", {**pb, "h": pb["h"] // 4}, 21))
    if F["orphan_item"]:
        items.append(item("ghost", "sprite", {"x": 0, "y": 0, "w": 8, "h": 8}, 5, entity="ghost"))
    return {"tick": S["tick"], "camera": {"x": 0, "y": 0, "zoom": 1, "w": 320, "h": 180}, "items": items}


OPS = {"hello": lambda r: HELLO, "reset": reset, "step": step, "perceive": perceive,
       "state_hash": state_hash, "layout": layout, "state_dump": state_dump}


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    if not line.strip():
        continue
    try:
        req = json.loads(line)
        rid, op = req["id"], req["op"]
    except (ValueError, KeyError, TypeError):
        send({"id": None, "error": {"code": "bad_request", "message": "unparseable request"}})
        continue
    if op == "quit":
        if args.hang_quit_after is not None and S["tick"] >= args.hang_quit_after:
            time.sleep(300)
        send({"id": rid, "ok": {}})
        sys.exit(0)
    try:
        if op not in OPS:
            raise Err("unknown_op", f"unknown op {op!r}")
        send({"id": rid, "ok": OPS[op](req)})
    except Err as e:
        send({"id": rid, "error": {"code": e.code, "message": e.message}})

if args.linger:
    time.sleep(120)
