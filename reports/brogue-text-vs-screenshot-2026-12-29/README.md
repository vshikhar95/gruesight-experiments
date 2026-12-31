# Text or screenshot? Short walks in Brogue (2026-12-29)

Does the text playtrace gives a player show as much as a screenshot of the game? The same model walked to something in plain view in Brogue CE, once from our text and once from the game's own screen.

## Answer

**With our text the model reached its target in 83 of 98 starts (85%), with screenshots in 47 of 98 (48%).** The difference is +37 points (95% interval +27 to +47), so the text passed both marks set beforehand: at least as good, and better. It also used fewer tokens.

| Mean per start | Text | Screenshot |
|---|---|---|
| Reached the target | **83 of 98 (85%)** | 47 of 98 (48%) |
| Input tokens | 35,329 | 65,107 |
| Output tokens, thinking included | 10,591 | 17,989 |
| Model requests | 6.5 | 10.5 |
| Steps used, of 10 | 4.7 | 8.3 |
| Cost | $0.0008 | $0.0013 |

In 38 starts only the text reached the target, and in 2 only the screenshot. One player died in each view. The tokens are lower partly because the text needed fewer steps: per request the difference is smaller (5,400 input tokens against 6,200).

This is about one game that is an easy case for text, one model and one kind of task. Read the limits below before citing it.

## How it was tested

- **Task:** walk onto one named thing, an item or a staircase, that is in plain view 8 to 25 steps away with no enemy in view. The player has 10 steps, and one step can hold many moves.
- **Starts:** 98, each from its own dungeon, that had not been looked at before. 100 were planned; the search found no fitting start for 2.
- **Player:** playtrace's own, `playtrace play`, with `deepseek/deepseek-v4.1-flash-1214` through OpenRouter (host Baidu, thinking at its default). Goal, rules and tools were the same words in both views. The screenshot player also got a description of the screen's layout and saw the full 1600x1000 screen after every step.
- **Score:** the recorded keys were played again, and the game's state says whether the player stood on the target.
- **Rules first:** the starts, the score and the pass marks were committed before the first scored start (`experiments/text-vs-screenshot/README.md`, part 3), and every start was scored once.

One technical fix came after the rules: 54 of the 196 games were done when the script stopped, because one start needed a longer walk than a single action allows. Long walks are now split. No finished game was repeated.

## Where the difference comes from

These splits were made after the score and are only descriptive.

| Target | Text | Screenshot |
|---|---|---|
| Item | 46 of 50 | 30 of 50 |
| Stairs up | 20 of 24 | 13 of 24 |
| Stairs down | 17 of 24 | 4 of 24 |
| 8 to 10 steps away | 44 of 47 | 25 of 47 |
| 11 to 14 | 21 of 27 | 12 of 27 |
| 15 to 25 | 18 of 24 | 10 of 24 |

- In the screenshot transcripts we read, the model usually picked the right target and lost time on exact squares: it was one square off, walked into walls, and corrected itself with single moves. Its steps held 2.0 moves on average, against 3.9 with the text.
- Of the 51 misses with a screenshot, 27 ended within three squares of the target (6 of 15 with the text). With more steps the screenshot would probably have reached more of them, so the size of the gap depends on the limit of 10. Practice with 6 steps showed the limit was too tight, and it was raised for both views before scoring.
- Six times the screenshot player stopped early without having reached the target. With the text that never happened.

## An earlier check on frozen positions

Before this, a free model (Particle-1) answered questions about 50 frozen positions: which neighbouring squares are blocked, where the nearest enemy is, how full the health bar is, and the first step of a route. It got 98% right with the text, 76% with a screenshot, and 99% with both (`positions/score.txt`). It used 1,121 input and 3,670 output tokens per position with the text, against 1,525 and 6,087 with a screenshot. Those positions were also used to improve the text, so that score helped to build the text and is not independent evidence.

## Limits

- **Brogue is an easy case for text.** It is drawn as characters on a grid of squares. Other games lose more when they are written down.
- **It compares our whole text with a bare screenshot.** Our adapter doesn't only copy the screen. It gives each thing's offset, column, row and walking distance, says what the eight squares around the player are, and lists where the unexplored part begins. All of it follows from what the player has seen, but the screenshot player has to work it out.
- **It covers reading the map and walking to something in view.** It says nothing about exploring, fighting or planning. Whole dungeons were tried first and dropped: in practice two models almost never reached level 2 with either view.
- **One model.** A model that reads images better could close the gap.
- **Targets had to be in plain view.** In practice the screen drew remembered things almost black, which was unfair to screenshots.
- The same people wrote the text, the test and this report.
- A step with many moves runs to its end even when a creature appears on the way, in both views.

## Files

- `score.txt`: the scorer's output. `results.jsonl`: one row per game. `starts.jsonl`: the starts, with the keys that lead to each.
- `transcripts.tar.gz`: what the model was shown and answered, without the pictures.

To repeat it, follow "Run it" in `experiments/text-vs-screenshot/README.md`. The 196 games cost $0.20 and took about 30 minutes, 20 at a time.
