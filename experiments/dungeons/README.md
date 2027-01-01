# Which players get deepest into a Brogue dungeon?

Several models and a person play the same dungeons with the same goal and the same limit. The game says who got there. The runs then go to a playtest review.

**Status, 2026-12-30:** the rules below were fixed after practice on dungeons 500 to 511 and before the first scored game. Every scored game ran on the same build of the game, tree `5123d954`. The tree in `adapters/brogue/adapter.toml` is newer: it only adds the capital R (relabel) key to the person's window.

## Rules

- **Goal:** arrive on level 4 alive. The game reports the level, so no model judges it. Falling down a chasm counts as going down. The results also give the deepest level each player reached.
- **Everything the game offers** is there for every player: items, aiming, help pages, auto-explore, travel to stairs and resting. Only what doesn't play the game is left out (saving, quitting, the autopilot, easy mode).
- **Limit:** 600 key presses, however many a player puts in one step. Auto-explore and travel cover many squares with one key, so this is a stop for a player that gets stuck, not a tight budget.
- **Why level 4:** `script` below, which has no model, reaches level 2 in all 12 practice dungeons (500 to 511) but level 4 in only 4 of them, so level 4 can still tell players apart.
- **Dungeons:** 20000 to 20009, which nobody has looked at.
- **One game** per player and dungeon. A game the player couldn't finish because its server or program failed is played again. Any other game counts, however it ended.

| Player | How it plays | What it remembers |
|---|---|---|
| DeepSeek V4.1 Flash, Particle-1 | gruesight's built-in player; any number of keys in a step | the whole game |
| Haiku 5.5 | Claude Code, started by gruesight; any number of keys in a step | the whole game |
| Nemotron 3.5 Decision 8B | `gruesight autoplay`: picks one key at a time, writes nothing | the last 4 changes on the screen |
| The same, `nemotron-history` | the same; added while the games were running, before it played any scored dungeon | every key so far and what changed after it |
| `script` | no model: presses the auto-explore key, takes the stairs once it sees them, fights what stands next to it and rests when hurt; never uses an item | - |
| A person | the game's own window (`adapters/brogue/gruesight/record.py`) | the whole game |

- **The person** plays one or more of the same dungeons, each once and without having seen it. Only first tries count. Games recorded before 30 December 2026 had only moving, resting and searching, for people and models alike, so they are not part of this comparison.
- The person sees the game's screen and the models get our text. So this isn't a test of text against screenshots; that one is in [`../text-vs-screenshot`](../text-vs-screenshot/README.md).
- Haiku's result is for Haiku inside Claude Code, which brings its own instructions and memory. The other language models share one player, so they can be compared directly.
- With 10 dungeons, only large differences mean anything. A person's one or few games are an example, not a rate.

## Run it

```bash
gruesight adapter fetch brogue
python3 experiments/dungeons/dungeons.py run games/brogue OUT --player script --seeds 500-503
NVIDIA_API_KEY=... python3 experiments/dungeons/dungeons.py run games/brogue OUT --player decide --policy nemotron-turns --seeds 500-503
OPENROUTER_API_KEY=... python3 experiments/dungeons/dungeons.py run games/brogue OUT --player builtin --model particle-ai/particle-1:free --seeds 500-503
python3 experiments/dungeons/dungeons.py run games/brogue OUT --player claude --model haiku --seeds 500-503   # Claude Code, signed in on this machine
python3 experiments/dungeons/dungeons.py person games/brogue OUT games/brogue/runs/RUN --try 1                # after record.py
python3 experiments/dungeons/dungeons.py score OUT
python3 experiments/dungeons/dungeons.py review games/brogue OUT DEST
```

`run` keeps finished games and goes on where it stopped. A paid model also needs `--max-usd` and `--max-game-usd`. Practice uses dungeons 500 to 599.

`review` copies each run's folder to DEST and adds two files: `result.json` (goal, limit, how the game ended, the game's build) and `steps.jsonl` (each step with the player's words, its keys, what happened, and the text a model gets at that point).
