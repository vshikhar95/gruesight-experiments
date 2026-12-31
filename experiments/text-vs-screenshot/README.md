# Text against screenshots, in Brogue

Question (project owner, 2026-12-29): is the text playtrace gives a player at least as good as a screenshot of the game? Brogue is turn-based, so timing plays no part.

**The result that counts is part 3, short walks:** does a player reach something it can see at least as often with our text? The frozen positions (part 1) were there to find and fix what the text gets wrong. Whole games (part 2) turned out too big for the question and are on hold.

## Part 1, frozen positions: design, fixed before the first model call

- **Positions:** 100, each from a different dungeon, levels 1 to 3, reached by a simple scripted explorer. Every second one has an enemy in view.
- **Views:** the same model gets the same position as **text** (what playtrace's `look` prints), as a **screenshot** (the game's own 1600x1000 screen in tile graphics), or as **both**. The rules and the questions are the same words in all three. With a picture the model is also told how the screen is laid out and how big a map square is. The text explains its own map symbols.
- **Questions:** which neighbouring squares are blocked; the nearest enemy, its side and its distance; how full the health bar is; and the first step of the shortest walk to a named thing. The right answers come from the game's own state, limited to what the player has seen. Exact match, except distance (within 1 square or 10%) and health (within 5 points).
- **Score:** the share of a position's questions answered right, averaged over positions. A reply with no usable JSON is wrong. A failed request (rate limit, outage) is retried and never scored.
- **Pass mark:** the text is **good enough** if the 95% bootstrap interval of (text minus screenshot) lies wholly above **-10 points**.
- **Also reported:** if (both minus text) lies wholly above 0, the text is missing something the picture shows. Scores per question are descriptive only.
- **Models:** free ones only (OpenRouter ids ending in `:free`, or NVIDIA's hosted models), at temperature 0.
- **Change after 15 replies, before any was scored:** replies were allowed 6,000 tokens and 120 seconds. Thinking kept ending near 4,550 tokens and some replies took almost 120 seconds, mostly with a screenshot, which would have held the screenshot back. Those replies were thrown away, the limits are now 16,000 tokens and 600 seconds, and all positions were asked again.

## Part 1, second goal, fixed before the first score

Project owner, 2026-12-29: fix the text until it is **better** than a screenshot, not only close to it. So:

- **Working set:** the 100 positions above (numbers 000 to 099). They give the first score, and wrong answers on them may be read to find what to fix.
- **Smaller first score, decided after 53 answers and before any was scored:** the free service allows about 1,000 requests a day, failed ones included, and part 2 needs them. So the first score uses positions 000 to 049 (150 requests), not all 100.
- **Held-out set:** 100 new positions (100 to 199) from other dungeons, made only once the text is frozen. Nobody reads their views or answers before the final score, and they are scored once per model.
- **New pass mark, on the held-out set:** the 95% interval of (text minus screenshot) lies wholly **above 0**.
- **The screenshot stays as strong as we can make it:** same questions, the screen layout explained, room to think. Any help added to the rules or questions goes to every view.
- **What may be fixed:** how the text presents what is on the screen. Never the questions, the right answers, or anything the screen does not show; and no line written only to answer one of the questions. Fixes that suit every game go into the adapter guide.

## Part 2, whole games: rules, fixed before the first game

Project owner, 2026-12-29: the text must be "at least as good as screenshots on reaching the goal", so the public version can cite this test.

- **Player:** playtrace's own (`playtrace play`), so anyone can repeat it, with a model that runs on one laptop. The run's config says what the player sees: the text, or the game's picture (`[store] sees = "picture"`).
- **Goal:** find the stairs down and arrive on level 2 alive, within 30 steps. One step can hold many moves. A scripted explorer that never plans needs 137 moves (median of 24 dungeons, 43 to 443).
- **Two views:** the same model plays the same dungeon once with the text `look` prints and once with the game's 1600x1000 screen. Goal, rules, tools and events are the same words. With the picture the player is also told how the screen is laid out. Neither gets the other's view, auto-explore or travel.
- **Memory:** both keep the last three rounds, views included.
- **Games:** 50 dungeons that nobody has looked at (seeds 20000 to 20049), so 100 games. Trying things out uses seeds 500 to 599 only. The number of steps, the memory and the model may still change after such a try, for both views alike, never after a game on the 50.
- **Pass:** with d = the share of dungeons where the goal is reached with the text minus the share with the screenshot, the text is **at least as good** if the 95% bootstrap interval of d over dungeons lies wholly **above -10 points**, and **better** if it lies wholly above 0. Scored once, after all games, and reported whatever comes out.
- **No verdict** if neither view reaches the goal in at least 10 of the 50: then the game was too hard for the model and a tie means nothing.
- **What 50 dungeons can tell:** if the two views end differently in 3 dungeons of 10, the interval reaches about 15 points to each side. So text that is only equal would often miss the mark; it passes reliably when it is about 15 points ahead.
- A request that fails is repeated. A game the model could not finish because its server went away is played again from the start; any other game counts, however it ended.

## What practice changed, before any game on the 50

- **Two practice dungeons, no game won in either view.** On the Mac the pictures came out at 800x500 instead of 1600x1000, so those games and the first local scores don't count. The adapter now finds the right window and refuses to save a picture of another size. The Particle-1 score was made on Linux with full-size pictures and stands.
- **The text** now names the places where the unexplored part begins, says how many steps on foot each thing is, and says when a creature is out of reach round a corner. All of it is worked out from squares the player has seen.
- **Both views** are told that the sealed dungeon exit is not the way down and how a move is written. They keep three rounds instead of six, to fit a laptop's memory.

- **Why the 50 dungeons are on hold.** Qwen 3.5 9B played four practice dungeons and reached level 2 in one, with both views, by jumping into a chasm. DeepSeek V4.1 Flash didn't in the one it played. A person needed 326 keys for that dungeon, about 11 a step. The games ended in fights and dead ends, which says little about text or screenshots.

## Part 3, short walks: rules, fixed on 2026-12-29 before the first scored start

Project owner, 2026-12-29: "Smaller test makes sense for us just checking if the emitted text is enough."

- **Task:** the player starts somewhere on levels 1 to 3 with one named thing in plain view (an item, or the stairs up or down), 8 to 25 steps away on foot over safe squares, and no enemy in view. It has to walk onto it within 10 steps. One step can hold many moves.
- **Starts:** 100, each from its own dungeon (seeds 30000 to 31999, 20 tried per start), reached by the scripted explorer of part 1. Half are items, a quarter stairs down, a quarter stairs up. If the explorer finds no start in its 20 dungeons, that start is left out.
- **Two views, one player:** as in part 2, `playtrace play` with the text or with the 1600x1000 screen; same goal, rules and tools. The player remembers all its steps and knows nothing of how it got there.
- **Model:** `deepseek/deepseek-v4.1-flash-1214` through OpenRouter, one host (Baidu), its own default for thinking.
- **Score:** reached or not, checked by playing the recorded keys again: the player stood on the thing, or took those stairs, at any moment. Stopping early, running out of steps or dying is a miss. Falling into a chasm is not taking the stairs.
- **Pass:** as in part 2. With d = share reached with the text minus share with the screenshot, the text is **at least as good** if the 95% bootstrap interval of d lies wholly above **-10 points**, **better** if wholly above 0; no verdict if neither view reaches 20%. Scored once, reported whatever comes out, with tokens for each view.
- **What 100 starts can tell:** if the views end differently in 3 starts of 10, the interval reaches about 11 points to each side.
- A start the model could not finish because its server failed is played again; any other counts.

**Result:** 83 of 98 with the text, 47 of 98 with screenshots; see [the report](../../reports/brogue-text-vs-screenshot-2026-12-29/README.md).

What practice changed (seeds 500 to 840, about 30 tries, none of them scored): 10 steps instead of 6, because careful small moves ran out on the right way; the target must be in plain view, because the screen draws remembered things almost black and the text does not; how to answer a question is spelled out; the first look no longer lists the walk that led there.

## What it can't show

- The same person wrote the text view and the questions. The text states some answers outright (the neighbouring squares, an enemy's offset), as playtrace's other adapters do; the route question is the one that has to be worked out from either view.
- **Brogue is an easy case for text.** The game is drawn as characters on a grid. The adapter adds things the screen doesn't spell out: each thing's offset, column and row, its walking distance, what the eight squares around you are, and where the unexplored part begins. All of it is worked out from what the player has seen, but the player with the screenshot has to work it out itself. So this compares our whole text with a bare screenshot, not letters with pixels.
- Part 3 measures reading the map and walking to something in view. It says nothing about exploring, fighting or planning.
- A step with many moves runs to its end, also when a creature appears on the way. That holds for both views.
- Part 1 measures reading one moment, not playing. Part 2 measures finding one staircase, not winning. Both cover Brogue and the models named, not the text of the other games.

## Run it

```bash
playtrace adapter fetch brogue
python3 experiments/text-vs-screenshot/compare.py positions games/brogue OUT
python3 experiments/text-vs-screenshot/compare.py ask OUT --provider openrouter --model particle-ai/particle-1:free
python3 experiments/text-vs-screenshot/compare.py score OUT --model particle-ai/particle-1:free
python3 experiments/text-vs-screenshot/reach.py starts games/brogue OUT --first 30000
python3 experiments/text-vs-screenshot/reach.py run games/brogue OUT --provider openrouter --model deepseek/deepseek-v4.1-flash-1214 --host Baidu --max-game-usd 0.02 --max-usd 0.8 --workers 20   # paid
python3 experiments/text-vs-screenshot/reach.py score OUT --model deepseek/deepseek-v4.1-flash-1214
python3 experiments/text-vs-screenshot/games.py run games/brogue OUT --model qwen3.5:9b --first 500 --games 5   # a local model, in Ollama
python3 experiments/text-vs-screenshot/games.py score OUT --model qwen3.5:9b
```

`ask` sends a dummy key; the environment's network layer adds the real one. `ask` and `run` resume where they stopped. OpenRouter's free models allow about 1,000 requests a day, failed ones included.
