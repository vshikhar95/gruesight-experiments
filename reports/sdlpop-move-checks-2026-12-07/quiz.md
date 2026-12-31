# Does qwen3-coder:30b read the SDLPoP screen? (2026-12-07)

12 screens from the 2026-12-02 pilot and diagnostic runs, replayed from `inputs.jsonl`; each replayed blind screen matches the stored text exactly. Truth comes from the replayed game (HP and guard HP checked against `state_dump`, neighbour tiles against the level file). Small, exploratory: the screens overlap, one answer each at temperature 0.

## Answer

Both. The false exit door comes from **our text**. Finding the tile next to the Prince is mostly **the model**, and our "N columns left" sentences do not rescue it. The pilot prompts were **not truncated**.

## Accuracy

| question | told off | told every turn | plain-words legend added |
|---|---|---|---|
| tile directly left | 7/12 | 6/12 | 8/12 |
| tile directly right | 5/12 | 4/12 | 5/12 |
| is there an exit door (truth: always no) | 0/12 | 0/12 | not in this condition |
| meaning of `p` / `D` / `_` / `S` (4, 3, 3, 2 screens) | 12/12 | 12/12 | 12/12 |
| room through the left edge | 11/12 | 10/12 | |
| Prince HP | 12/12 | 12/12 | |
| guard HP or "no guard" | 12/12 | 11/12 | |

`Room 4` and `3<tool_call>` were scored as 4 and 3. All wrong answers were checked against the map rows; one is borderline ("floor" for a loose floor).

## Controls

| exit-door question | screens with no exit door, answered "no" | screens with a door carved in, answered "yes" |
|---|---|---|
| observation as the pilot sent it | 0/12 | 3/3 |
| Legend line removed | 12/12 | 3/3 |
| Legend lists only symbols on this screen | **12/12** | 3/3 |
| plain-words sentence added, old Legend kept | 1/12 | |

- Not a general yes-bias: "is there a chomper" 12/12 and "is there a sword" 12/12 correct. Swapping the choice order to "no, yes" still gave "yes" 12/12.
- The carved screens also say "level exit door N columns left" in words, so they show the model can still say yes, not that it can find `E` in the map.
- Map only (the Left/Right sentences removed): left and right 11/24, the same as always answering "floor".
- With the sentences present, most misses repeat something the sentence puts 2 or more columns away: 8 of 12 (told off), 8 of 14 (told on).

## Worst misreadings

1. Exit door: "yes" on every screen, including room 10, which has no door of any kind. In diagnostic run 002 the same model wrote "I've successfully completed Level 2, room 5 by climbing through the exit door." Correct: there is none, and it never left room 5.
2. Pit, Prince at column 7: right tile "wall". Correct: floor (the wall is 2 columns right, as the text says).
3. Start room: left tile "floor" (after restart: "wall"). Correct: entry door, and the text says "1 column left".
4. Room 10: right tile "wall". Correct: spikes ("spikes 1 column right; wall 2 columns right").
5. Room 10: room through the left edge "4". Correct: none (4 is the up edge).

The pilot's "sword at position 6,1" (column 6 is a pillar) did not reproduce when asked directly.

## Truncation: none

- Ollama 0.40.8, same server process for all pilot runs. Log: `default_num_ctx=32768`, every slot `n_ctx_slot = 32768`, every request `truncated = 0`. `ollama ps` during this quiz: CONTEXT 32768 (`play` and this script send no `num_ctx`).
- All 1220 recorded `input_tokens` of the 22 runs match a prompt size in the server log (one to one). Max input 30574, max input plus output 30960.
- In the 18 pilot runs (full history) prompt tokens never went down. In the 4 diagnostic runs they do, because `history_steps = 8` trims. Their max was 11970. They logged up to 20 messages, not the README's 18: continue messages and a first round with three calls.
- **Close call:** told-map run 005 reached 94% of the window, and 3 of 18 pilot runs passed 26000. A longer budget with full history would overflow. What Ollama does then was not tested.

## Harness text problems

- The adapter hint "use step 4..12" was in the help shown in 22/22 runs, and the parser rejects `step` (`src/command.rs`). None of 2223 input segments in those runs used it.
- The Left/Right sentences never name pillars. Room 6 says "plain floor to the room edge" with a `p` next to the Prince, and the start room skips the pillar at column 6 (where the model saw a sword). For the room-6 right tile, "pillar" comes from the map only; the model's "wall" is wrong either way.
- The generic help example is `hold right 10; hold jump 5` (22/22 runs). SDLPoP has no `jump` button. This is a likely source of the pilot's `jump` errors (not tested).
- Map symbols are explained only by the one Legend line (plus `@` and `M` in the map header). It lists symbols that are not on screen, and omits `/` (moving gate). No help hint or told text explains them, apart from told-map saying the room-5 door is not the exit.
- With `history_steps = 8` the help result drops out of later requests after 8 rounds; only the told text is re-sent.

## Suggested next steps (not tested in play)

List only on-screen symbols in the Legend; state the adjacent tile on each side in words; remove the `step` hint and the `jump` example.

## How the quiz prompt differs from `playtrace play`

Same endpoint, system prompt, first user message and exact observation text. Told text is appended to the observation; in `play` that is the last message, here the question follows it. Differences: one earlier tool call only (no help result, hints, notebook or history), no tool definitions, an added user message with the question and choices, temperature 0 and seed 0 (`play` sends neither), about 1.1k prompt tokens. This is an easier setting than play, so read the accuracy as a likely upper bound. The pilots ran without a set temperature (model default 0.7).

## Re-run

`python3 -I -B screen_quiz.py <game>/runs <scratch copy of the game at 03cc67a>` writes `quiz.json`.
