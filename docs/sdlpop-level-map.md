# SDLPoP level map and the level 2 door (2026-12-02)

Analysis only. The map is never shown to players (owner's rule: knowledge handed to the player is not learning).

## The answer

The owner's picture was close but not quite right. In sdlpop-memory-1, players **did** go left: 108 of 120 runs entered room 4, the room left of the start. What stopped them is not missing text. Three things did, and the door wording is one of them.

1. **Most "coming back" is dying.** 103 deaths in 73 of 120 runs (read from the run traces). 65 were the sword guard in room 4, 37 were the fall into room 10, 1 a fall in room 4. 102 of the 127 moves from room 4 or 10 back to room 5 happen at a level restart, so the player did not decide to return. Only 25 are the player walking back (24 runs). The room-4 guard was killed in only 2 of 108 runs that met him, and 80 of 120 runs tried a button name the game does not have (`attack`); the help never says how to fight. The loose floor in room 4 (cols 7-8) collapsed in all 108 entries.
2. **The text calls the entry door an exit door.** The door in room 5 is the door the Prince walks out of at the start. It shuts behind him within 3 ticks and never reopens. The text says `open exit door (press up to leave)` in the first observation of 96 of 96 runs from the start, then `closed level door`, and the map legend says `E exit door`. Nothing says "entry" or "will not reopen". This explains the 24 runs that walked back on purpose: every one of them then tested that door, and all 24 final summaries mention it. Inherited notes repeat the wording (47 of 70 runs that saw notes saw one about opening that door). Notes did not change outcomes: runs with at least one death were 22, 26, 25 in the none, lmgame, reflect groups.
3. **The real goal is far away and needs a button.** The exit door is in room 23, opened by a button in room 9. The path from the start is 14 rooms, all but two moves going left. No text tells the player any of that, and only 1 of 120 runs got past room 4 (lmgame-107, room 6, at its act 34).

Not the explanation: **missing neighbour info.** Every observation already has `Screen edges: left edge -> room 4, right: none, ...` (adapter.c:487-492), and 84 of 96 runs from the start walked to room 4. **Step budget** is not what limits progress (runs over 40 acts got no further), but 40 acts is likely too few for a full clear (about 16 commands for the bare route, plus the room-4 fight at about 19). The player prompt has no objective sentence at all, so "the exit door is the goal" is the model's prior; the text and the prior point the same way and cannot be told apart here.

Confidence: medium-high that deaths dominate (counted from traces); medium that the door wording drives the 24 deliberate turn-backs (from behaviour and final texts: every `thinking` block in all 120 transcripts is empty, so reasoning is not visible).

## Level map (from `scripts/sdlpop_level_map.py`, reads the level files, no game edits)

```
python3 -I scripts/sdlpop_level_map.py <sdlpop dir> [levels] [--text] [--rooms 4,5,10|all]
```

Level N is `data/LEVELS/res(2000+N).bin`, 2305 bytes (the `level_type` struct, src/types.h:228). Links are adjacency only: walls, shut gates and drops are not in them, so a path length is a lower bound.

**Level 2** (start room 5, row 1 col 3, facing left):
- Entry door: room 5 (row 1, cols 2-3). Exit door: room 23 (row 1, col 3). The only button for it is the opener in room 9 (row 1, col 1).
- Route start to exit door, 14 rooms: `5 L 4 L 6 L 1 U 22 L 11 L 18 L 7 L 13 L 15 L 16 L 19 L 21 U 23`.
- Route start to the opener: the same to 21, then `L 2 U 9`. From 9 the exit door is one move right.
- Gates: room 7 (row 0, col 9) starts shut, room 13 (row 1, col 5) starts open, room 18 (row 0, col 9) starts shut. Gate rule: the file modifier 1 means open at load, anything else shut (seg008.c:1183).
- Other buttons: opener room 11 opens the room-18 gate; closer room 13 shuts the room-13 gate; closer room 18 shuts the room-7 gate; opener room 18 (row 0, col 7) opens the room-7 and room-18 gates.
- Room 10 is a dead end (only link: up to 4). Room 4 links: left 6, right 5, down 10.

**Check against memory-1:** the route played there, 5 then 4 then 10, is edges 5-left-4 and 4-down-10. Both exist, and 10 is a side branch, not the route. The route continues 4-left-6, which 1 of 120 runs reached.

Room grids (tile types, row 0 on top, `E` level door, `L` loose floor, `p` pillar, `T` torch, `d` debris):

```
room 5:  p.....p..#   room 4:  #.........   room 6:  _p..######   room 10:  #..#######
         pTEET_p..#            p__T_T_LL_            _p_^pL_T_p             #..p__p..#
         #######dd#            #._p__p__#            #####_pP_#             #d^####dd#
```

**Level 1** (start room 1, row 0 col 0; exit door room 9 row 1 col 3, its opener in room 9 row 0 col 0; route `1 D 2 R 3 R 9`): memory-1 played only level 2, so level 1 is read from the file but **not checked against play**. Rooms 13, 18 and 24 have links with no reverse link (flagged in the output).

Not verified: the start direction decode (0xFF = left, from `dir_FF_left`); the unrequested ASCII characters for buttons are mine; the grids show tile type only, not modifiers; no guard positions beyond room 4.

## Where the wording comes from (sdlpop repo, read-only, line numbers in `playtrace/adapter.c`)

- :402 `tile_noun`: tile 16 gives `open exit door (press up to leave)` when open, `closed level door` otherwise. It cannot tell entry from exit.
- :384 draws both halves of the door as `E`; :502 the legend says `E exit door`.
- :231 `find_start_level_door()` already finds the entry door but the text does not use it.
- :487-492 the `Screen edges` line (works, keep).
- The closed door is not a barrier: players walk through it both ways. It is only not an exit.

## Recommendations for the rerun

Observation (change goes to the sdlpop repo, own session; none of these show the map):
1. Word the door in the start room as the entry door: "entry door (shut behind you, does not reopen)". Keep "exit door" for the other door. Fixes a misleading text, hands over no route.
2. Fix the stale column on the first `look` of the room-4 checkpoint (it says column 0, "guard same column", the next look says column 9; 17 of 24 first moves from that checkpoint were "right").
3. Owner's call: say how to fight in the help (80 of 120 runs tried `attack`). It is game-mechanics knowledge, so it also decides what the study measures.
4. Think about whether the rerun should start where deaths matter less (the room-4 guard and room-10 pit cause 103 deaths in 73 runs, which swamps any note effect).

Progress measure ("progress along the route"):
- Per room, route distance = BFS distance from that room to the exit door over the links. Progress of a run = (start distance) minus (smallest distance reached), taken as a **maximum over the run, not the last room**, because restarts put the player back in room 5. Room 10 counts 0 (a side branch).
- Add milestones: reached room 9, pressed the room-9 button, reached room 23, left the level.
- Count deaths and restarts separately; report progress per attempt as well as per run.
- Caveat: links are adjacency, so the distance is a lower bound; use it as an ordering, never as a proof a move works. Also check the level start-room list per level before using it for other levels.

Viewer: one static SVG per level, rooms as boxes placed by the file's `roomxs`/`roomys` editor coordinates (check they are filled on these files; otherwise a layout from the links), links as lines, the route highlighted, the entry and exit doors and buttons marked. Overlay for a run or arm: time spent per room, visit order, and a skull per death. Analysis page only, never written into anything a player reads (not under `players/`, `skills/`, prompts).

## Found on the side

The owner's auto-memory index (`MEMORY.md`) and user context appear in the context of the player transcripts (checked in one, reported for all 120). The profile README says the player is cut off from the owner's setup. This is a harness issue, not a game one; its effect on play is not measured. Worth a look before the rerun.

## Helper scripts

- `scripts/sdlpop_level_map.py` (+ `test_sdlpop_level_map.py`, synthetic level, real-data test skips without the game).
- `scripts/sdlpop_memory1_rooms.py <ledger> --expect 120`: room sequence per run from `trace.jsonl`; asserts the row count.
