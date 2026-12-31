# Transfer cell: the same notebooks, starting from a later spot (sdlpop-memory-1)

**Descriptive only.** 8 readers per arm, started at the first entry to room 4 of level 2 (tick 44) instead of the level start. The pre-registration keeps this cell outside the statistical tests, so there are no p-values or intervals here. With 8 sessions an arm, gaps between arms can easily be chance.

## Per arm

| measure | none-t | reflect-t | lmgame-t |
|---|---|---|---|
| readers | 8 | 8 | 8 |
| invalid / leaked / zero-act sessions | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| **median deaths per act** (primary outcome) | **0.029** | **0.029** | **0.009** |
| lowest to highest reader | 0.000 to 0.057 | 0.000 to 0.061 | 0.000 to 0.043 |
| readers with no death | 2 of 8 | 2 of 8 | 4 of 8 |
| total deaths / total acts | 10 / 325 = 0.031 | 7 / 240 = 0.029 | 5 / 243 = 0.021 |
| deaths per 1000 game ticks, pooled | 2.432 (4112 ticks) | 0.151 (46306 ticks) | 1.939 (2578 ticks) |
| deaths per 1000 game ticks, median reader | 2.654 | 1.895 | 1.037 |
| typical act of first death (Kaplan-Meier median) | 23 | 21 | 39 |
| sessions that never died (censored) | 2 | 2 | 4 |
| median rooms before room 10 or first restart | 1 | 1 | 1 |
| median route progress (waypoints 5, 4, 10) | 2 | 2 | 2 |
| cost, USD: play + recognition probe | 0.1454 + 0.0041 | 0.1543 + 0.0049 | 0.1325 + 0.0042 |

## How to read this

- Deaths are counted only after tick 44. The first 44 ticks in each trace belong to the parent run: its room 5 entry is not counted, and the acts counted are only the reader's own. Checked on all 24 sessions.
- The room count starts at 1 (room 4, where the session begins). Route progress is at least 2 for everyone, because room 4 is already the second waypoint. Neither number can be compared with the main arms.
- `learning-curve-2026-12-02.md` shows a median of **2** rooms for these arms, not 1. The difference is the parent run's room 5: counting it gives 2 in all three (checked). The frozen code leaves it out, which is what this page does.
- Room 10 is a death pit (prereg section 2), so route progress 3 means the player fell into it, not that it got further.
- A death reloads the level at its start (room 5), not at room 4. So only play up to the first death is really "from the later spot".
- **lmgame-t session 115 ended after only 4 acts** because the player's shell command was refused (a harness problem, not a game event). No pre-registered rule excludes it, so it counts above, as a session with no death. Without it, the lmgame-t median would be 0.019 instead of 0.009 (7 readers). The apparent lmgame-t edge rests partly on this one session.
- Session 115 is not the only one with a refused command. Sessions with at least one: none-t 117; reflect-t 40, 47; lmgame-t 41, 115. The others played on.
- Game ticks vary a lot between sessions. The longest, reflect-t session 47, ran 43112 ticks, which dominates that arm's pooled per-tick figure. Use the median-reader row for ticks.
- The median deaths per act of all three arms match the ones already in `learning-curve-2026-12-02.md` (0.029, 0.029, 0.009).

## Per reader

| arm | session | notebook chain | deaths | acts | deaths per act | ticks after fork | rooms |
|---|---|---|---|---|---|---|---|
| none-t | 26 | - | 1 | 34 | 0.029 | 385 | 1 |
| none-t | 34 | - | 2 | 35 | 0.057 | 420 | 1 |
| none-t | 50 | - | 2 | 68 | 0.029 | 1085 | 1 |
| none-t | 63 | - | 2 | 46 | 0.043 | 502 | 2 |
| none-t | 66 | - | 0 | 28 | 0.000 | 306 | 1 |
| none-t | 67 | - | 0 | 37 | 0.000 | 504 | 2 |
| none-t | 111 | - | 1 | 34 | 0.029 | 369 | 2 |
| none-t | 117 | - | 2 | 43 | 0.047 | 541 | 1 |
| reflect-t | 71 | 1 | 1 | 34 | 0.029 | 902 | 2 |
| reflect-t | 105 | 1 | 0 | 14 | 0.000 | 444 | 2 |
| reflect-t | 40 | 2 | 1 | 41 | 0.024 | 349 | 1 |
| reflect-t | 114 | 2 | 1 | 33 | 0.030 | 338 | 1 |
| reflect-t | 86 | 3 | 0 | 29 | 0.000 | 421 | 2 |
| reflect-t | 82 | 4 | 2 | 33 | 0.061 | 367 | 1 |
| reflect-t | 46 | 5 | 1 | 36 | 0.028 | 373 | 1 |
| reflect-t | 47 | 6 | 1 | 20 | 0.050 | 43112 | 1 |
| lmgame-t | 70 | 1 | 0 | 20 | 0.000 | 250 | 2 |
| lmgame-t | 98 | 1 | 1 | 28 | 0.036 | 182 | 1 |
| lmgame-t | 29 | 2 | 0 | 36 | 0.000 | 441 | 1 |
| lmgame-t | 33 | 2 | 1 | 53 | 0.019 | 482 | 1 |
| lmgame-t | 37 | 3 | 0 | 25 | 0.000 | 544 | 2 |
| lmgame-t | 115 | 4 | 0 | 4 | 0.000 | 28 | 1 |
| lmgame-t | 119 | 5 | 1 | 31 | 0.032 | 322 | 1 |
| lmgame-t | 41 | 6 | 2 | 46 | 0.043 | 329 | 1 |
