# Notes probe: do good notes help a Haiku player? (pre-registration, 2026-11-28)

This file is written and committed before the first session. Nothing below changes after that commit; any departure is listed in the report.

## Question

Does a Haiku player that reads good notes get further than one that reads none? The writer and the reader are separated: **Sonnet wrote the notes** (Block A), **Haiku reads them**. A second arm gives Haiku the notes a Haiku relay chain wrote for itself (often wrong).

## Fixed setup

- **Game:** Mari0 1-1, binary at HEAD, pinned into the study dir by relay.sh. The players are isolated-profile Haiku (`players/claude`, agent `player`), using the no-path wrapper (bdf6786) and the allow rule `Bash(playtrace:*)`.
- **Checkpoints.** Each was forked once. Every session forks the same checkpoint run at the same tick.

| | run | forked from | tick | Mario | other state |
|---|---|---|---|---|---|
| A | `mari0/runs/probe-ckA` | root `20261128T045656Z-s7` (`new --start 1-1 --seed 7 --mode blind --facts experience`), at tick 0 | 0 | x 2.6, y 12.25, small, on the ground; control from tick 0 (Block A and the relay start here) | time 400; goomba#1 at x 22.1 |
| B | `mari0/runs/probe-ckB` | Sonnet Block A N:0 run `20261127T192336Z-s0-cyc0s` (0 deaths, 3 lives), at tick 1885 | 1885 | x 50.8 (2.8 tiles past pipe 3's right edge at 48), small, on the ground, facing right | goombas at x 44.3 (behind pipe 3, walking into it), 54.5 and 56.0 (ahead, walking right, away from Mario) |

  - B's state follows the brief only approximately: on the ground just past pipe 3, with nothing about to hit Mario. Every Block A state between pipes 3 and 4 has goombas around (6 candidates were checked). In this one, the nearest goomba ahead is 3.7 tiles away and walking away. It will turn back at pipe 4.
- **Session:** 40 acts (max turns 55), relay prompt with no relay line:
  ```
  The playtrace CLI is `playtrace`, already set to this session's run: write `playtrace act <command>`, with no run directory.
  Start with: playtrace act look
  A notebook for this game persists across runs; read it or add to it if you want.
  Play about 40 act commands; the session ends after the last one.
  ```
  - **Every arm gets the notebook line, `note`/`notes` and `--notes=both`**, the none arm with an empty notebook. Only the notes' content differs between arms.
  - EXPERIENCE is windowed to the session (`--experience-since-fork`).
  - Each session gets its own fresh copy of its arm's source notebook, so nothing leaks between sessions. A note a player writes stays in its own copy.

## Arms and notes

Notes come verbatim from their source files with their original `evidence`, `writer` (blind, agent) and `build` (b74c158, the current game build). They are in reports/notes-probe-2026-11-28/notebooks/ (not published). No arm has more than 5 notes, so all are shown, newest first.

**Classification rule (Sonnet notes).** Positions are in tiles: pipe 3 is at 46-48, pipe 4 at 57-59, the first pit at 69-70, the B?B blocks at about 77-80, and the flag at 198. Sonnet's "flag ~N" is read as x ≈ 198 - N.
- A note is **ahead of B** if every place it names is at x ≥ 48; generic mechanics ("full jump rises 4.8") count as placeless.
- It is **behind B** if every place it names is at x < 48.
- A note naming places on both sides is **mixed** and goes in neither B arm.
- At A every 1-1 note is ahead.
- Within an eligible set, the newest 5 by `created` are used, the same rule the NOTES block uses to display notes.

| arm | ids (oldest → newest) | chars | why |
|---|---|---|---|
| A-matched | febdd934, f6c5c314, abda607a, 1706332d, 505c2b87 | 1114 | newest 5 of the 12 Sonnet notes (all are ahead of A) |
| B-matched | 3eafd94c, 05505607, febdd934, f6c5c314, abda607a | 1246 | newest 5 of the 6 Sonnet notes wholly ahead of B (77521c68, the 6th, is left out) |
| B-presence | 7807ca57, 1706332d | 423 | **only 2** Sonnet notes are wholly behind B (start to pipe 3); not padded |
| haiku (A and B) | 25457162, dcc447b2, 5d2eddb6, efd5d88c, 85f4bd2b | 1595 | newest 5 of the relay pilot's final R-notes notebook (7 notes). "The same rule" is read as the display rule (newest 5); no Haiku note is wholly ahead of B, because their x frames are inconsistent |
| none | (empty notebook) | 0 | |

- **Mixed notes, excluded from B:** 77521c68 (eligible, but not in the newest 5), 368d9a6d, ded83dd7, 371bf6de, 505c2b87. 505c2b87 is about landing on pipe 3's top (behind) and the goombas between pipes 3 and 4 (at B).
- **B-presence is weaker than designed:** 2 notes and 423 characters, against B-matched's 5 and 1246. Matched vs presence therefore differs in amount as well as usefulness.
- **Pre-checked with a harness `look` on scratch forks** `probe-vis-A` and `probe-vis-B`, which no session uses: every arm's NOTES block lists exactly its ids. The tags are `[unchecked]` unless the note has a claim.
- **After the run:** a count-only grep of one transcript per arm for `NOTES (yours` and the arm's ids.

**Cells:** A has none, matched and haiku; B has none, matched, presence and haiku. n = 8 per cell, 56 sessions. The order is fixed by `random.Random(20261128).shuffle` and stored in reports/notes-probe-2026-11-28/plan.tsv (not published).

## Outcomes

**Primary (pre-registered):**
- **Metric:** the furthest progress in the session: `progress_rank` from `metrics.py --base=parent`. That is the furthest x in 1-1 from flight events after the fork and the final look. A session that leaves 1-1 ranks above every session that doesn't. After a game over (restart at 1-1), the maximum still counts.
- **Test:** matched vs none at each checkpoint, separately. Exact two-sided Mann-Whitney (analyze.py `mwu_exact`), with Cliff's δ and a bootstrap 95% CI.
- **Two tests, reported as they are.** Each at α = 0.05; a Bonferroni reading (0.025) is also given.
- **Power:** n = 8 vs 8 detects only large effects, roughly |δ| ≥ 0.7. The smallest possible p is 0.00016. A non-significant result is not evidence of no effect.

**Secondary (descriptive, no claims):**
- deaths per session (`fail` events after the fork);
- deaths within ±2 tiles of a spot a shown note warns about (spots below). The none arm is scored against the matched arm's spots at the same checkpoint, as its chance baseline;
- matched vs presence (B), and haiku vs none (A, B): the same MWU, labelled exploratory;
- **echo:**
  - a session command (the words after `playtrace act`) echoes a shown note if it equals a command quoted in the note, or if any 4-word window of it appears in the lowercased note text;
  - windows that occur in `help` or in the session's EXPERIENCE lines are excluded;
  - baseline: none vs that checkpoint's matched notes;
- **note-writing rate** (sessions with at least 1 `note`) and **whether `notes` was run**, from the session's command log;
- game overs and acts per session.

**Warned spots (x, tiles; from the note text, interpreted by me):**
- 3eafd94c, 05505607, abda607a: the first pit, 69.5. 3eafd94c also names the B?B goombas, 79.
- f6c5c314: the first pit, 69.5.
- febdd934: the first pit 69.5 and the B?B goombas 79.
- 1706332d: pipe 3, 47.
- 505c2b87: the pipes 3-4 gap, 48-57.
- 7807ca57: in front of pipe 3, 44.
- **Haiku notes, using their own stated numbers:**
  - 25457162: 8, 17, 22, 33, 42 and 55;
  - dcc447b2: the first goomba, 12-16;
  - 5d2eddb6: 22 and 37.5;
  - efd5d88c: 37.5 and 41;
  - 85f4bd2b: 11 and 21.

## Guards, exclusions, budget

- **Guards as in Block A:**
  - modelUsage lists only Haiku, or the run aborts (exit 3);
  - a session over $0.20 aborts the run (exit 4);
  - a changed pinned binary aborts the run (exit 5);
  - the cost cap is checked before each session.
- **Exclusions:** a session must have status `ok` (replay ok, ingest ok, adapter `quit`). INVALID rows are excluded from every test and listed in the report. **No silent reruns.** If more than 1 session in a cell is INVALID, the cell is reported as it stands.
- **Empty sessions** (0 acts) are valid and stay in.
- **Budget:** cap $4. Expected about 56 × $0.025 ≈ $1.4.
- No main relay is run, and nothing is pushed.
