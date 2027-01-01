# The memory ladder (research framing, 2026-12-02)

gruesight's research question, stated plainly: **does an LLM agent get better at a game from its own play, and which kind of memory makes that happen?** Each condition below is one rung; a rerun compares a few rungs on the same game state. Owner framing, 2026-12-02.

## The unit

- A **chain simulates one player**: writer 1 is its first playthrough, writer 2 its second (with writer 1's memory), readers are repeat tries of its third. The chain is the sample, so n = number of chains, not readers.
- Model weights stay frozen except on rung 3. "Learning" means later play is better because of earlier play in the same game, against the same setup with no memory.
- Every remembered fact must trace back to the agent's own runs. Knowledge we hand over is a control, not learning.

## Rungs

| Rung | Memory | Status |
|---|---|---|
| 0 | none (each run starts fresh) | control; memory-1 |
| 1 | notebook written by the agent | memory-1 (inconclusive) |
| 1b | curated notebook: after each run a **dreamer** step reads the notebook plus that run's evidence (window is a setting: last run, last two runs, last few episodes) and keeps, merges, corrects or drops each note, every survivor keeping its evidence pointer. Today's reflection only adds notes; the dreamer reconciles the whole notebook | idea |
| 2 | harness-recorded facts from its own play (rooms visited and how they connect, deaths and where, which inputs worked), shown as a growing **game/level knowledge graph** rather than free text, plus the notebook | next, cheapest |
| 2b | recalled moments: the few past moments most relevant to where the agent is now | idea |
| 2c | skill library: named, reusable action sequences built from what worked | idea; targets "knows what to do, can't execute" |
| 3 | plus a local model fine-tuned on its own play; a new fine-tune replaces the current one only if it beats it on held-out states (champion/challenger) | later (W4) |
| 3b | rung 3 per game vs per genre (does a platformer model transfer?) | later |

## Controls (not learning, needed to read results)

- **Floor:** rung 0.
- **Ceiling, "told" arm:** a correct guide handed to the agent (room map, real controls). If even this does not help, the limit is execution, not memory.
- **Borrowed memory:** notes from another model or another game; separates learning from your own play from being given lessons.

## Cross-cutting axis: prior knowledge

Any rung can be run at any disguise level: original, names disguised, custom levels, changed physics. 24 of 24 memory-1 pilot players named the game despite disguised names, so names alone do not hide it.

## What memory-1 taught (method, not result)

Entry door worded as an exit (fixed in adapter 03cc67a); "furthest place" was really the last place (fixed); evidence too thin to check most notes; 40 steps cannot finish level 2 (exit is 14 rooms away); 6 chains per arm too few; players end runs on their own (Luna pilot: 8-29 of 100 steps). Per-chain look (`reports/sdlpop-memory-1/learning-curve-2026-12-02.md`): deaths per act fall across playthroughs on average, but only 3 of 6 chains improve, and rooms reached stay flat.

## Longer chains

A learning curve needs 5-10 playthroughs per simulated player, with a budget players actually spend (no early quitting). Long chains are cheap on free or local models.

## Next rerun (proposal)

Rungs 0, 1, 2 plus the ceiling arm; at least 12 chains; a measure that rewards getting further (route progress from `scripts/sdlpop_level_map.py`), not only dying less; no early quitting: runs continue until the step budget (owner, 2026-12-02). Details in `docs/release-checklist.md` (not published).
