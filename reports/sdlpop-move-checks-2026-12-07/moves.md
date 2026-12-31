# Can level 2 moves be done with playtrace step commands? (2026-12-07)

No model was called. A script searched for each move using only `hold` and `wait`, then every found sequence was run through the real `playtrace` CLI (`check_moves.py`: 9 of 9 pass).

## Answer

**Yes. Every target move works, and none needs anything the step language cannot say.** So when a player fails here, it is not because the command language cannot express the move. What the player is told and shown has gaps (see below), so this does not prove the whole fault is the model's.

## Moves

The "survives" column changes one input's length by 1 or 2 ticks, one at a time, and counts how many changed sequences still reach the goal. A tick is 1/12 s. Exact step lines and expected results are in `fixtures.json`.

| Move | Steps | Survives | Notes |
|---|---|---|---|
| Leave start room to the left | `hold left 33`, `wait 8` | 8/8 | |
| Fall in the pit, climb out (up only) | `hold right 30; wait 30`, `hold left 1; wait 20`, `hold up 20; wait 20` | 22/22 | Must turn to face left; `up` at least 16 ticks without a break |
| Same, hang then climb (short steps) | same first two lines, then `hold shift up 8`, `hold shift 12`, `hold shift up 8`, `wait 30` | 30/30 | The text shows "hanging"; a `wait` while hanging drops him |
| Running jump over the loose floor | `hold left 16`, `hold left up 6; wait 30` | 11/12 | Run-up must be 15 to 18 ticks |
| Hit the guard once | `hold left 33`, `wait 37`, `hold shift 1; wait 8` | 11/14 | |
| Kill the guard (fixed rhythm) | run-up, `wait 34`, then 3 x `hold shift 2; wait 13; hold up 2; wait 7` | 26/58 | Full HP; 6 short lines |
| Kill the guard (short, tailored) | 10 lines | 15/61 | Full HP; fragile |
| Kill the guard (long, tailored) | 21 lines | 83/115 | Ends on 2 HP |
| Reach room 6 | short kill, then `hold left 28; wait 20` | 23/69 | Mostly inherits the short kill's fragility |

- Splitting changes nothing. For all 9 moves, one `;` list, the listed lines, and one `act` call per input gave the same final hash. `replay` verified each run.
- The survival counts include trailing waits that hardly matter, so they look kinder than they are. They also assume the player sends the rest unchanged; a player who looks between steps can correct.

## What plain `hold left N` does from the start (then wait)

| N | Result |
|---|---|
| 1 to 14 | stays in room 5 |
| 15 to 18 | pokes into room 4 and comes back to room 5 |
| 19 to 30 | stops on the loose floor in room 4, which drops him to the lower floor (no HP lost) |
| 31 or more | runs across into the guard (the longer the run and wait, the more hits taken) |

The start-room pit is to the right, so going left never falls into it.

## Gaps and loose floor (what is actually there)

- The start-room pit is 2 tiles wide with a wall behind it, so there is nothing to jump to.
- Room 4 has no one-tile gap with floor on both sides. The one real crossing is the 2-tile loose floor (columns 7 and 8), which is what the jump above clears.
- The loose floor drops to room 4's own lower floor, not straight into room 10.

## The guard: random players killed him 10 to 17% of the time, and most died

1500 random players per group, all starting by running or jumping into room 4:

| Player | Killed guard | At full HP | Prince died |
|---|---|---|---|
| Fixed rhythm, never reacts | 253 (17%) | 88 | 896 |
| Reacts only to the shown column distance | 152 (10%) | 42 | 1124 |
| Script reading hidden pixel positions and animation frames (770 settings) | 109 (14%) | not counted | not counted |

The three use different strategies, so the rows do not measure what extra information is worth. What they show: no precise timing is needed to win sometimes.

- Holding each press 1, 2 or 4 ticks wins about equally often (66/374, 72/356, 85/353). 8 ticks wins less (30/417).
- In the fixed-rhythm group, strike on a steady beat with no parry won 40 of 386; strike plus parry won about twice as often (86 of 382, 88 of 364).

## Problems on our side that could mislead a player

None of these stops a move. Whether they caused any model failure was not checked.

1. **Fighting is mostly blind.** The text shows columns to the guard, HP and "sword drawn". It does not show that the guard is mid-strike, or where in a column anyone stands. Checked: `hold left 45; wait 14` stops 2 ticks before a guard hit lands, and neither the text nor any sound event warns of it. Yet the told-controls text says a parry only works while the opponent is mid-strike.
2. **Columns jump around during a fight.** The reported column shifts with the sword animation, even by two at once.
3. **The pit text does not say to face the ledge.** It says "ledge to climb 1 row up, 1 column left". Facing right, neither `hold up` (up to 40 ticks) nor the shift-hang way got him out.

Hold length in the pit is not on this list: the way the adapter hint and told text describe it (hold shift to hang, then up) works in short steps. Only the `up`-alone way needs a long unbroken hold.

Side finding: the game adapter leaves one temporary folder behind every time it starts (the game writes into it, so the cleanup fails). Harmless to play; they pile up in the system temp folder.

## Limits

- Runs were made with `new` (seed 0, level 2) on a temporary clone of the game at commit 03cc67a, not by forking the checkpoint run, because, from reading the code, that writes into the game's run database. The tick-0 hash matches: `ea11ddaeeb9c3a3b`.
- The guard's behaviour depends on the exact history. The fights show "winnable through the step language from this state", not that the same lines work after a different approach.
- Survival counts and the 1500-player groups were measured by driving the adapter directly, not through the CLI.
- Only `new`, `fork`, `act` and `replay` were used. The model players' own step path was not run.
- Model transcripts were not read.
- Close to the 30 minute search cap in total. Every target was found.

## Files

- `fixtures.json`: step lines and expected room, column, row, HP, guard HP, tick, hash.
- `check_moves.py [game dir] [playtrace binary]`: replays them through the CLI.
- `search.py [game dir]`: regenerates `fixtures.json` and prints the counts above (about 3 minutes on 10 cores).
