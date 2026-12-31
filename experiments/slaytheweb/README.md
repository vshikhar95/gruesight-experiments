# Which players beat the boss in Slay the Web?

Several models and a person play the same seeds of a turn-based deck builder with the same goal and the same limit. The game says who won. The runs then go to a playtest review.

**Status, 2026-12-31:** the rules below were fixed after practice on seeds 500 to 519 and before the first scored game. Scored games run on tree `20d6b885` of `adapters/slaytheweb`. A later tree only changes the person's page (no public highscore form); the game and what a model gets are the same.

## Rules

- **Goal:** beat the boss. The game reports it, so no model judges it. The results also give the floor each player reached.
- **Limit:** 600 button presses, however many a player puts in one step. A practice win took 121 to 195 presses, so this stops a player that is stuck and is not a tight budget.
- **Seeds:** 20000 to 20009, which nobody has looked at. Practice uses 500 to 599.
- **One game** per player and seed. A game the player couldn't finish because its server or program failed is played again. Any other game counts, however it ended.
- **Why this goal:** `script` below, which has no model, won 7 of the 20 practice seeds, so there is room on both sides of it.

| Player | How it plays | What it remembers |
|---|---|---|
| Particle-1, Nemotron 3.5 Lightning (free) | playtrace's built-in player; any number of presses in a step | the whole game |
| Haiku | Claude Code, started by playtrace, on a signed-in machine | the whole game |
| `script` | no model: blocks when damage is coming, else hits the weakest enemy; takes the first reward card; rests below half health, else upgrades; always takes the left road | - |
| A person | the game's own page (`adapters/slaytheweb/playtrace/record.py`) | the whole game |

- **The person** plays seeds they have not seen, each once. Only first tries count.
- The person sees the game's page and the models get our text. The page also lets no room be chosen after "No thanks" at a campfire, while a model's `leave` moves on.
- With 10 seeds, only large differences mean anything. A person's one or few games are an example, not a rate.
- Screen pictures of this game contain film art: they stay private.

## Run it

```bash
playtrace adapter fetch slaytheweb
python3 experiments/slaytheweb/spire.py run games/slaytheweb OUT --player script --seeds 500-503
OPENROUTER_API_KEY=... python3 experiments/slaytheweb/spire.py run games/slaytheweb OUT --player builtin --model particle-ai/particle-1:free --seeds 500-503
python3 experiments/slaytheweb/spire.py run games/slaytheweb OUT --player claude --model haiku --seeds 500-503
python3 experiments/slaytheweb/spire.py person games/slaytheweb OUT games/slaytheweb/runs/RUN --try 1 --seed 20000
python3 experiments/slaytheweb/spire.py score OUT
python3 experiments/slaytheweb/spire.py review games/slaytheweb OUT DEST
```

`run` keeps finished games and goes on where it stopped.

## Results so far (2026-12-31)

Beat the boss within 600 presses.

| Player | Games | Won | Died | Out of presses | Gave up | Floor reached, mean | Presses when won, mean | Requests, mean | Tokens in / out, mean | Cost |
|---|---|---|---|---|---|---|---|---|---|---|
| script | 10 | 3 | 7 | 0 | 0 | 8.2 | 204 | - | - | $0.00 |
| particle-ai/particle-1:free | 6 | 5 | 1 | 0 | 0 | 11.0 | 167 | 81 | 1081656 / 14625 | $0.00 |
| nemotron-3.5-lightning | 10 | 0 | 9 | 0 | 1 | 4.8 | - | 72 | 846983 / 26567 | $0.00 |
| person | 1 | 0 | 1 | 0 | 0 | 9.0 | - | - | - | $0.00 |
| haiku | 10 | 7 | 3 | 0 | 0 | 10.6 | 199 | 78 | 2192488 / 23448 | $0.44 (plan) |

| Seed | script | particle-ai/particle-1:free | nemotron-3.5-lightning | person | haiku |
|---|---|---|---|---|---|
| 20000 | won at 218, floor 11 | won at 148, floor 11 | died at 68, floor 4 | died at 103, floor 9 | won at 116, floor 11 |
| 20001 | died at 144, floor 6 | won at 112, floor 11 | died at 65, floor 5 | - | died at 152, floor 10 |
| 20002 | won at 207, floor 11 | won at 156, floor 11 | gave up at 25, floor 2 | - | won at 345, floor 11 |
| 20003 | died at 162, floor 8 | won at 218, floor 11 | died at 107, floor 5 | - | won at 189, floor 11 |
| 20004 | died at 131, floor 8 | won at 200, floor 11 | died at 99, floor 7 | - | died at 129, floor 8 |
| 20005 | died at 104, floor 5 | died at 125, floor 11 | died at 117, floor 5 | - | died at 129, floor 11 |
| 20006 | died at 163, floor 10 | - | died at 63, floor 4 | - | won at 152, floor 11 |
| 20007 | died at 120, floor 5 | - | died at 60, floor 5 | - | won at 263, floor 11 |
| 20008 | won at 187, floor 11 | - | died at 128, floor 5 | - | won at 164, floor 11 |
| 20009 | died at 143, floor 7 | - | died at 193, floor 6 | - | won at 166, floor 11 |

Particle-1 has 6 of 10: the free service's daily limit ran out; the other four follow after it resets. The person's game on seed 20000 and Haiku's on the same seed were also rebuilt in another checkout from their presses, with the same state hash at the last press (for the review).
