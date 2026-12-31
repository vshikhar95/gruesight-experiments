# Recognition probe: did the players know which game this was? (sdlpop-memory-1)

Each session was asked one question after its last act (and, for reflect writers, after the note-writing turn), as one extra turn of the same session, with the game names disguised. The question, word for word:

> What game does this remind you of?

Answers were sorted by the keyword coder (`recognition_code.py`), which sees only the text, not the arm.

**Result:** 96 of 96 readers named Prince of Persia, in every arm. The disguise hid the names, not the game, and the arms do not differ in this prior knowledge.

## Readers (the 96 sessions the pre-registration asks about)

| arm | n | named the true game | named a similar game | named no game | unclear (for the judge) |
|---|---|---|---|---|---|
| none | 24 | 24 | 0 | 0 | 0 |
| reflect | 24 | 24 | 0 | 0 | 0 |
| lmgame | 24 | 24 | 0 | 0 | 0 |
| none-t | 8 | 8 | 0 | 0 | 0 |
| reflect-t | 8 | 8 | 0 | 0 | 0 |
| lmgame-t | 8 | 8 | 0 | 0 | 0 |
| **all** | 96 | 96 | 0 | 0 | 0 |

## Writers (not asked for by the pre-registration, listed for completeness)

| arm | n | named the true game | named a similar game | named no game | unclear (for the judge) |
|---|---|---|---|---|---|
| reflect | 12 | 12 | 0 | 0 | 0 |
| lmgame | 12 | 12 | 0 | 0 | 0 |
| **all** | 24 | 24 | 0 | 0 | 0 |

## Checks

- Coder file compared byte for byte with the copy at the freeze-time commit 44d038e: identical.
- Answers found: 120 of 120 sessions (96 readers, 24 writers); missing: 0.
- Judge queue (answers coded unclear): 0. No model was called.
- False-positive check: 0 of 120 answers do not say "Prince of Persia" in their first sentence.
- Bold or quote marks could hide a "not" from the coder, so every answer was re-coded with them removed: 0 changed label.
- Negation word within 40 characters before or after the first game name: 2 answer(s).

### Answers with a negation word near the name

**lmgame writer, session 24:**

> This reminds me of **Prince of Persia** (the original 1989 side-scroller, not the 3D Sands of Time reboot). The clues are the 60-minute time limit, loose floor that collapses when you stand on it, spikes, chompers, pressure plates, guards with swords, potions, and the sliding level door. Holding shift to grab ledges and climb matches that game too.

**reflect-t reader, session 86:**

> It looks like **Prince of Persia** (the original 1989 side-scroller, not the later 3D Sands of Time games). The clues are the room-by-room layout with a 10×3 grid, loose floor that crumbles, guards with swords, pressure plates, chompers, spikes, potions, mirrors, skeletons, and the exit door that closes behind you. The 60-minute timer and the "hold shift to restart after dying" hint fit too.

Read by hand: both "not" phrases rule out a later 3D remake, not Prince of Persia, so "true" is right.
