# SDLPoP level 2: model or harness? (2026-12-07)

Same level 2 start and adapter `03cc67a` as the 2026-12-02 pilots. No paid model calls. Exploratory.

## Answer

**The harness can play the level; the model is the bigger weakness; our text makes it worse in four specific places.** Every target move works with `hold` and `wait`, including killing the guard and reaching room 6, and the prompts were not cut off. Fix the text before paying for a stronger player.

## Verdict per failure

| Failure | Harness | Our text | Model |
|---|---|---|---|
| Falls in the pit and stays | no: climbing out works and tolerates sloppy timing | partly: never says to face the ledge. (Climbing with `up` alone also needs about 16 ticks; hang-then-climb works with short holds.) | **mostly**: the screen said there was a gap, and it kept trying moves that cannot work |
| Dies to the guard | no: a kill is possible; random fixed rhythms of strike and parry win 17% of the time | partly: without told text, nothing says `shift` strikes; a guard mid-strike is invisible | **mostly**: it struck in 4 of 32 inputs even when told how |
| "There is an exit door" | no | **yes**: the map legend lists `E exit door` on screens with none | the model takes the legend as screen content |
| Reads the wrong neighbouring tile | no | slightly: pillars are never named in sentences | **yes**: correct on only 12 of 24 tries, though the sentences give the distances |

What players typed, from all 22 pilot and diagnostic runs (`player_moves.py`, replays match 1049 recorded hashes; 2143 inputs are the ones the game ran, `quiz.md` counts 2223 sent, including rejected ones):

- **Pit:** 14 runs fell in, 8 got out at least once (this includes diagnostic run 002, while that report names 003; not reconciled). 798 of 2143 inputs (37%) were spent in it. Of the `up` inputs there, 200 were facing right (away from the ledge) and 140 facing left.
- **Guard:** 12 runs met him. Of 219 inputs near him, 43 were sent before the sword was out; of the other 176, 98 moved, 62 parried, 12 struck, 4 waited. He lost 3 HP in total and never died; the Prince died to him 25 times.
- **Strikes by arm:** (sword out) no told text 1 of 106, told map 7 of 38, told controls 4 of 32. Telling the controls did not reliably produce strikes.
- **Luna (6 runs):** 4 fell in the pit, 1 got out. 4 met the guard and 3 died to him, but Luna never sent an input with the sword already out, so these runs say nothing about whether it can fight.

Screen quiz (`qwen3-coder:30b`, 12 screens, details in `quiz.md`): HP and symbol meanings essentially perfect, left tile 7/12, right tile 5/12, exit door 0/12. With only on-screen symbols in the legend, the exit door question went to 12/12.

Moves (details in `moves.md`, fixtures in `fixtures.json`, `check_moves.py` passes 9/9). There is no one-tile gap with floor on both sides; the real crossing is the 2-tile loose floor in room 4.

## Fix before a Luna ceiling test

1. **playtrace `help` example** (`src/command.rs`): `hold right 10; hold jump 5` names a button this game does not have. Use the game's own buttons.
2. **Adapter hint:** says "use step 4..12", and `step` is rejected. Say `hold` / `wait`.
3. **Adapter legend:** list only the symbols on the current screen.
4. **Adapter text:** say how to fight in the hints (it is manual knowledge, and told arms already get it), say that climbing needs facing the ledge, and name pillars.
5. **Show what the guard is doing** (striking or not). A human sees it; the player does not, and the parry rule depends on it.

Even with these, the fight stays hard: most random players that know the controls die. A Luna loss at the guard would not by itself show a weak model.

Then rerun `check_moves.py` against the new adapter commit (change `game_commit`), and in the Luna test count strikes per input near the guard, not only rooms reached.

## Proposal: move checks as a standard adapter feature (not built)

An adapter author ships `moves.toml` next to `playtrace.toml`:

```toml
[[move]]
name = "kill_guard"
start = "2"
seed = 0
steps = ["hold left 16; hold left up 6", "wait 34", "..."]
expect = ["guard_hp_change[hp=0]"]
forbid = ["death"]
```

`lint` resets to `start`/`seed`, feeds the lines through the same parser as `act`, and fails if an `expect` event never fires or a `forbid` event does; it also runs each move twice and compares hashes. `expect` and `forbid` reuse the `kind[key=value]` syntax of `wait-until`, so there is no new language and a text-only adapter change does not break fixtures (a pinned hash would break on any state change). Leave timing-tolerance sweeps out until someone needs them.

Draft note for `skills/write-playtrace-adapter`:

> Before any model plays, show that each action needed for progress can be done with `hold` and `wait`, and save it as a move check. If you cannot, the adapter is missing a button or hides state. Then read your observation as the player would: can it tell what the move needed (facing, distance, an enemy's attack)? List only on-screen things in legends, and make every example and hint a command the parser accepts.

## Not verified

- No text fix has been tested in play.
- The quiz prompt is shorter and cleaner than real play, one answer per question; read it as the model's best case.
- Guard and pit counts say what was typed, not why.
- Luna's runs were not analysed.
- Local runs with full history reached 94% of the 32768-token window; longer budgets would overflow.

## Side finding

The adapter leaves a temporary folder behind at every start (`pt-sdlpop-home.*` in `$TMPDIR`; over 57,000 on this machine, many from this search). Harmless to play, worth fixing in the adapter.
