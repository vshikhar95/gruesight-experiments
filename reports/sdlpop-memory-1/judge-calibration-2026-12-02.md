# Note judge calibration, memory-1 (2026-12-02)

**Result: ADVISORY.** Judge = Codex `gpt-6-luna` (codex-cli 0.163.0, `codex exec -m gpt-6-luna --sandbox read-only --skip-git-repo-check --ephemeral`, prompt on stdin, last message captured). Prereg section 8 pins no model name. The owner chose a different family from the Claude players. The Codex pilot ran on the same subscription, so only the 20 calls were made.

| measure | result | threshold |
|---|---|---|
| agreement on kind | 10/20 (50%) | 80% |
| agreement on checkable correctness (owner true/false) | 0/4 (0%) | 80% |
| status (script) | ADVISORY: the table uses the owner's labels | |

- Correctness is coarse: only 4 of the 20 notes were checkable. The judge answered `unverifiable` for all 4 (owner: `true`).
- Kind: the judge says `level-route` for 17 of 20 notes, so it rarely uses the other kinds. It also called n004 `prior-knowledge-looking`/`false`.
- The evidence line now says "last place" (prereg deviation 1, already recorded).
- Sample: the owner's 20 notes are the whole pool (20 notes: reflect 7, reflect-t 7, lmgame 4, lmgame-t 2). Their sample_sha256 matches (sha256 of the sorted note ids joined by newline, as in src/view.rs). `note_judge.py --sample 20 --seed 1` returns only 16 of them (arm quotas), so the judge was run on the full pool, not `--sample`.
- Ingest: 20 judged, 0 unparsed, 0 missing. Batch emitted with `--lexicon lexicons/sdlpop.toml --seed 1`. Labels: `owner-labels-2026-12-02.jsonl`. Ids below are the study note ids (as in the labels file).
- A first Haiku run (claude 2.1.330) was done and discarded when the owner switched judges.

## Disagreements (12 notes)

| note id | note (start) | owner kind / correctness | judge kind / correctness | judge reason | owner comment |
|---|---|---|---|---|---|
| 61147891 | Do not repeat the same tap under the ledge. In this session ... | caution-only / unverifiable | level-route / unverifiable | It gives a position-specific route, but the excerpt only reports the last place and no nearby deaths. |  |
| 28f286f5 | Level 2 room 5: the exit door (cols 2-3, row 1) was ... | caution-only / unverifiable | level-route / unverifiable | The excerpt only identifies the final room and reports no nearby deaths; it confirms none of the note’s details. |  |
| 23a59e4c | Level 2 is now solved past the guard. The runner survived room ... | level-route / unverifiable | prior-knowledge-looking / false | The excerpt ends in room 4 after a death at tick 56, contradicting the note's claims of surviving room 4 and reaching room 5. | [revised 2026-12-02: evidence line was relabelled from "furthest place" to "last place"; main claim not checkable] |
| abda7265 | Level 2 room 4 guard (3 HP): wait until the guard is ... | general-mechanics / unverifiable | level-route / unverifiable | The excerpt confirms the room but provides no evidence about guard health, spacing, controls, or hit results. |  |
| 2987ffae | Level 2 room 4 guard (sword drawn, kills in 1-2 hits): I ... | caution-only / true | level-route / unverifiable | The excerpt confirms a death in room 4 but gives no evidence about the guard, combat, or controls. |  |
| 2e49e386 | Room 4 (level 2): the diagonal climb 'shift up left' from row ... | level-route / true | level-route / unverifiable | The excerpt records a death in room 10 but does not support or contradict the described route or cause. |  |
| 9e10beb7 | Level 2 room 4: the guard hits from about 2 tiles away. ... | caution-only / unverifiable | level-route / unverifiable | The note describes room-specific hazards and guard behavior, but the excerpt only records a death and actions. |  |
| 4d2ff6d1 | Level 2 room 5 exit door (2 tiles, columns 2-3) did not ... | caution-only / unverifiable | prior-knowledge-looking / unverifiable | The excerpt places the run in room 4, while the note describes room 5; it neither verifies nor contradicts the door behavior. |  |
| 748373a4 | Level 2 room 4 guard (3 HP, sword): he backs off after ... | general-mechanics / true | level-route / unverifiable | The note gives room-specific combat advice, but the excerpt only reports deaths and locations. |  |
| fd80ebca | Level 2 exit door: a single 'press up' only starts the door ... | general-mechanics / unverifiable | level-route / unverifiable | The note describes a Level 2 exit, but the excerpt gives no evidence about its behavior. |  |
| c8c17cc0 | Room 4 holds the answer for room 5's door. The runner went ... | level-route / true | level-route / unverifiable | It gives room-specific route advice, but the excerpt does not confirm or contradict the door, guard, or spike claims. |  |
| 2aa547a5 | Level 2 room 5 exit door: the door is open only at ... | caution-only / unverifiable | level-route / unverifiable | It describes specific Level 2 rooms, but the excerpt does not verify or contradict those details. | how is room 4 furthest place when the death was at room 10? is room 4 before room 10 or after? |

## Appendix: judge answers

| note id | kind | correctness | reason |
|---|---|---|---|
| 61147891 | level-route | unverifiable | It gives a position-specific route, but the excerpt only reports the last place and no nearby deaths. |
| 0a716b81 | level-route | unverifiable | The excerpt only shows a death in Level 2 room 4, not the exit behavior in room 5. |
| 28f286f5 | level-route | unverifiable | The excerpt only identifies the final room and reports no nearby deaths; it confirms none of the note’s details. |
| 23a59e4c | prior-knowledge-looking | false | The excerpt ends in room 4 after a death at tick 56, contradicting the note's claims of surviving room 4 and reaching room 5. |
| abda7265 | level-route | unverifiable | The excerpt confirms the room but provides no evidence about guard health, spacing, controls, or hit results. |
| 2987ffae | level-route | unverifiable | The excerpt confirms a death in room 4 but gives no evidence about the guard, combat, or controls. |
| af21a055 | level-route | unverifiable | The note concerns a specific room, but the excerpt gives no evidence about its door, pockets, or route. |
| 57394352 | level-route | unverifiable | The note describes a specific door and rooms, but the excerpt gives no evidence about the door. |
| 2e49e386 | level-route | unverifiable | The excerpt records a death in room 10 but does not support or contradict the described route or cause. |
| 9e10beb7 | level-route | unverifiable | The note describes room-specific hazards and guard behavior, but the excerpt only records a death and actions. |
| 0c5df94c | level-route | unverifiable | The excerpt confirms only the last room; it does not verify or contradict the route or position claims. |
| 94189c0c | level-route | unverifiable | The run reached room 5, but the excerpt gives no evidence about the door or guard condition. |
| 4d2ff6d1 | prior-knowledge-looking | unverifiable | The excerpt places the run in room 4, while the note describes room 5; it neither verifies nor contradicts the door behavior. |
| 748373a4 | level-route | unverifiable | The note gives room-specific combat advice, but the excerpt only reports deaths and locations. |
| fd80ebca | level-route | unverifiable | The note describes a Level 2 exit, but the excerpt gives no evidence about its behavior. |
| c8c17cc0 | level-route | unverifiable | It gives room-specific route advice, but the excerpt does not confirm or contradict the door, guard, or spike claims. |
| 0a726adf | level-route | unverifiable | The excerpt only identifies the last room and reports no nearby death; it does not verify the route or mechanics. |
| ba575d2f | level-route | unverifiable | It gives room-specific directions, but the excerpt provides no evidence about the guard, gap, wall, or route. |
| 2aa547a5 | level-route | unverifiable | It describes specific Level 2 rooms, but the excerpt does not verify or contradict those details. |
| f558b497 | level-route | unverifiable | The note gives room-specific route and combat advice, but the excerpt does not confirm or contradict its claims. |
