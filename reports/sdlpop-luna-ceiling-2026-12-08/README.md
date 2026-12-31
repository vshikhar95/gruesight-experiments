# Luna ceiling test, SDLPoP level 2 (exploratory, 2026-12-08)

Pilot only: 6 runs per arm, one excluded, so these numbers never become a result. Every number below is from `summarize.py` (output in `summary.json`), except the earlier-pilot figures, which are quoted from their own READMEs.

## Answer

**Handing Luna a correct guide did not clearly help.** Both arms mostly stayed stuck in room 4 (the guard room). The guide's effects were two small ones: the told players never fell into the room 5 pit, and they landed more guard hits. Neither is enough to call it a win at this size.

- **Route progress is the same.** The typical run in both arms got as far as room 4 (median 2 on the route scale below). Rooms past room 4: 2 of 5 told runs against 1 of 6 none runs. Nobody got beyond route position 4 (room 1) of 14.
- **Deaths are the same.** Median 5 for told, 4 for none, nearly all to the room 4 guard. Told deaths ranged from 2 to 8.
- **Guard fighting looks a little better with the guide, but it is noisy.** Mean strikes landed 2.2 (told) against 0.83 (none); exact p = 0.316. Strikes taken were about the same (6.2 vs 7.17).
- **The pit disappeared.** None of the 5 told runs spent an input in the room 5 pit; all 6 none runs fell in and got out, spending 27% of their inputs there. This is the one clear guide effect. My guess is that the map's "room 5 left goes to room 4" sent them left at once. I did not test that.
- **How sure can we be with 6 vs 5? Not very.** The route test gives p = 0.697, deaths p = 0.727, strikes landed p = 0.316. These are exact tests of "do the two arms differ at all", and none is close to small. With these spreads (one or two runs make the whole difference), 6 vs 5 could only have shown a huge gap. A modest real effect would be invisible.

**What it means for memory:** the told ceiling is low. Even a correct map and correct controls did not get Luna past the guard in most runs, so the limit here looks like **execution** (winning the fight), not missing knowledge. By the ladder's logic (`docs/memory-ladder.md`), a rung 1 or 2 memory arm is unlikely to show much in route progress at this budget. That is a guess from 5 vs 6 runs, not a finding.

## What was run

- **Players and arms.** Codex `gpt-6-luna` (subscription, cost recorded as 0) through the manifest `[player]` block. Two arms:
  - **told arm**: the checkpoint carries a 24-line guide (`told-guide.txt`, sha256 `f9cde50e...1e94`): the real controls (including how to strike and parry, and that there is no `jump` button) plus the level 2 room links and the exit button, the same text as the 2026-12-02 told pilot, with controls first, then map.
  - **none arm**: no guide, no memory, empty notebook.
  - Neither arm is disguised (the guide uses real button names).
- **Budget.** **Step budget** (the number of game steps a run may take) 50, hidden at the start. **No early quitting:** when Codex stops with steps left, the harness resumes the same session with "The run continues: N steps left. Keep playing." (`continue_until_budget`, at most 20 **resumes**, meaning one more nudge). Runs needed 1 to 6 resumes (table). This message does reveal how many steps are left after the first stop.
- **Game.** SDLPoP fork at `d0505705ef949a44c953f8b70e157b22d7ba8d1d` (the 2026-12-08 text fixes: on-screen-only legend, guard strike shown, adjacent pillars named, facing near ledges, corrected hint), cloned and pinned, level 2 start, tick-0 hash `ea11ddaeeb9c3a3b`. The source repo was not touched.
- **Binary and manifest.** Pin `8fe3b6527a07da38` (playtrace `eac623a`); `experiment.toml`, `smoke.toml` and `arms/` are committed with the report. Both experiments are exploratory and sealed in the workspace (`sdlpop/sdlpop-luna-ceiling-2026-12-08`, 12 of 12 rows, verify passed).
- **Precondition: 9 of 9 move checks.** `move-checks.txt` is the CLI replay of `reports/sdlpop-move-checks-2026-12-07` against the new pin, from a scratch copy with `game_commit` updated (the sealed folder is untouched). 9/9 passed. It was run twice, once before and once after the binary was rebuilt for the fixes below; the file holds the second run (binary `8fe3b6527a07da38`).
- **Help example.** `hold right 10; hold jump 5` named a button SDLPoP does not have. It now reads `hold right 10; wait 5` (`src/command.rs`).

### Two harness fixes the smoke runs forced

Resuming a Codex session did not exist, so a first Luna run would have quit by itself again, as in the old pilot.

1. **Codex resume added.** `players/codex/run-child.sh` now resumes the same Codex session (`codex exec resume <thread>`), using a new `playtrace resume-prompt` that applies the same rule as the tool loop.
2. **The first smoke (`...smoke-2026-12-08`) found two bugs.** Each resume started a fresh game connector, which refuses the first step of a session that "may not have seen" the last result, so 7 of 63 calls were refused and three resumes in a row did nothing; and token counts were summed although Codex reports them cumulatively (11.9M against 1.76M real). Both are fixed (`PLAYTRACE_RESUMED`, last `turn.completed` usage). The second smoke (`...smoke-2026-12-08b`) ran 50 steps with no refused step (apart from the final run-closed) and sane token counts. These runs are in the workspace but not in the table.

## Results

**Route progress** counts how far along the route to the exit (rooms 5, 4, 6, 1, 22, 11, 18, 7, 13, 15, 16, 19, 21, 23; `scripts/sdlpop_level_map.py`) a run's furthest room is, 1 = room 5 (start), 2 = room 4, 3 = room 6, 4 = room 1, 14 = the exit room. A strike is **landed** when the guard's HP drops, **taken** when the Prince loses HP with a hurt sound while the guard is present (inferred; the game does not record the cause). The **pit** is the drop in room 5.

All runs ended at the 50-step budget except told #12.

| arm | # | route (room) | past room 4 | deaths | landed / taken | pit inputs of all | resumes |
|---|---|---|---|---|---|---|---|
| none | 2 | 2 (4) | n | 5 | 0 / 11 | 8 of 64 | 1 |
| none | 4 | 4 (1) | y | 3 | 3 / 4 | 9 of 63 | 1 |
| none | 5 | 2 (4) | n | 4 | 0 / 4 | 30 of 69 | 5 |
| none | 8 | 2 (4) | n | 2 | 0 / 5 | 29 of 55 | 1 |
| none | 10 | 2 (4) | n | 5 | 1 / 9 | 9 of 51 | 3 |
| none | 11 | 2 (4) | n | 4 | 1 / 10 | 13 of 61 | 3 |
| told | 1 | 3 (6) | y | 2 (one in room 6, spikes) | 6 / 1 | 0 of 50 | 1 |
| told | 3 | 2 (4) | n | 8 | 0 / 12 | 0 of 112 | 6 |
| told | 6 | 4 (1) | y | 2 | 3 / 3 | 0 of 50 | 1 |
| told | 7 | 2 (4) | n | 5 | 1 / 9 | 0 of 53 | 4 |
| told | 9 | 2 (4) | n | 5 | 1 / 6 | 0 of 52 | 3 |
| told | 12 (excluded) | 2 (4) | n | 3 | 0 / 3 | 0 of 20 | 1 |

Per arm (mean / median / range). Main column: the sealed set, where the run that ended early is left out.

| measure | none (n 6) | told (n 5) | told with #12 kept (n 6) |
|---|---|---|---|
| route progress | 2.33 / 2.0 / 2-4 | 2.6 / 2 / 2-4 | 2.5 / 2.0 / 2-4 |
| runs past room 4 | 1 | 2 | 2 |
| deaths | 3.83 / 4.0 / 2-5 | 4.4 / 5 / 2-8 | 4.17 / 4.0 / 2-8 |
| strikes landed | 0.83 / 0.5 / 0-3 | 2.2 / 1 / 0-6 | 1.83 / 1.0 / 0-6 |
| strikes taken | 7.17 / 7.0 / 4-11 | 6.2 / 6 / 1-12 | 5.67 / 4.5 / 1-12 |
| strike inputs per input with the sword drawn (near the guard) | 0.268 | 0.308 | 0.308 |
| share of inputs spent in the pit | 0.27 | 0.0 | 0.0 |
| ended at the budget | 6 of 6 | 5 of 5 | 5 of 6 |
| p, route progress, none vs told (exact Mann-Whitney) | 0.697 (none vs told n 5) | | 1.0 (none vs told n 6) |
| p, deaths | 0.7273 | | 0.9481 |
| p, strikes landed | 0.316 | | 0.5887 |

The **exact Mann-Whitney p** asks: if the arm labels were shuffled at random, how often would the gap be at least this big? Values near 1 mean "no sign of a difference"; below about 0.05 would be a sign. None of ours is.

**Why told #12 was excluded.** It ended after 16 of 50 steps with reason `turn_cap`. This was the network, not the model: Codex logged 23 "Reconnecting... stream disconnected" errors, no step could complete, and the 2400-second wall limit ended the session (`stop_reason` `wall_time`, the harness's name for it is `turn_cap`). No other run had a reconnect. The manifest excluded `ended_early` runs so the experiment could seal; keeping #12 in changes no conclusion (right column above). Since the aim was "no early quitting", 11 of 12 runs ran to budget and the 12th did not through no fault of the player.

Guide visible to the player: yes for all 6 told runs, no for all 6 none runs (checked from the Codex session logs). Visible is not the same as read: I cannot tell from these logs whether Luna acted on it. Luna tried the nonexistent `jump` button in 0 runs; refused steps were few (one unknown button in 3 none runs, one unknown command in one told run, and the final `run_closed` when the budget ended). All models reported `gpt-6-luna`; 572 steps replayed with matching hashes.

## Against the earlier pilots

These differ in more than the arm, so treat this as context, not a test.

| | Luna pilot, 2026-12-02 (none) | Told pilot, 2026-12-02 (qwen3-coder) | This test, none | This test, told |
|---|---|---|---|---|
| player | Luna | local qwen3-coder:30b | Luna | Luna |
| game text | before the 12-08 fixes, names disguised | before the fixes | fixed | fixed |
| steps | ended by itself after 8-29 (budget 100) | 50, resumed | 50, resumed | 50, resumed |
| past room 4 | 0 of 6 | 1 of 6 (told-map), 0 of 6 (none, told-controls) | 1 of 6 | 2 of 5 |
| fell in the pit | 4 of 6 (1 got out, per the move-check report) | not measured | 6 of 6 (all got out) | 0 of 5 |
| deaths per run | 4 deaths in 3 of 6 runs (but runs were 8-29 steps) | told-map 3.17, none 2, told-controls 1 | 3.83 | 4.4 |

Reading it: with the same resume rule, a stronger player (Luna) and fixed text, runs are longer, and 1 of 6 (none) and 2 of 5 (told) got through room 4's guard against 0 of 6 before, but the told effect is as small here as it was for the weaker local model. The old story (guide does not move the guard fight) holds with a stronger player. I cannot say how much of "more got past" is the text fixes, the longer runs or luck.

## What this means for the next rerun

1. **Do not spend a full memory-ladder rerun on route progress at 50 steps with this setup.** The ceiling arm barely moved the needle, and 6 vs 6 has no power. Nearly all deaths are to the same room 4 guard.
2. **Test the execution limit directly first.** The cheap next arm is a guide that includes the fight itself: the move checks show a hold/wait sequence that kills the guard (`kill_guard`, `kill_guard_rhythm`). Hand that rhythm to Luna as told text. If that gets runs past room 4, memory rungs have room to show a gain; if not, the limit is the model's timing.
3. **If a rerun is run anyway,** use more runs per arm (at least 12), score landed strikes per sword-drawn input and the share of runs past room 4 (route progress is too coarse), add a retry/health rule for network outages so a lost run is replaced, not excluded, and keep the old `none` arm as the floor.
4. **Redo cost:** no dollars (subscription); the 12 runs were played one after another and the one outage used up the 40-minute wall limit. Runs are played one at a time, so wall time grows with the run count; the outage alone cost the 40-minute wall limit.

## Caveats and what I could not confirm

- Exploratory, 5 vs 6, one model, one level. The guide text is the same as the earlier told pilot, not re-tuned.
- The `none` and `told` arms use different presets (`read` and `told`), as in the told pilot. Checked in `src/settings.rs`: the two presets differ only in the `told` fact channel, so the guide text is the only planned difference between the arms.
- "Taken" strikes and the cause of HP loss are inferred from sounds and HP drops; "landed" is the guard HP dropping after the guard appears.
- That the map sent told players away from the pit is a guess.
- The earlier-pilot columns come from their READMEs and a different player, text version and budget.
- The Codex resume feature was added for this test and proven live on two smokes and the 12 runs; it is covered by one fake-codex test, not by Codex's own contract.
