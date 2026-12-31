# SDLPoP memory study: one-player learning curve (sdlpop-memory-1)

Descriptive and exploratory, not pre-registered. Each chain is read as one simulated player: writer 1 = 1st playthrough, writer 2 = 2nd playthrough (with writer 1's notes), the 4 readers = 3rd playthrough (with both writers' notes). Compared with the no-notes arm's readers (first playthroughs).

Metrics reuse the prereg definitions: deaths = `death` events with tick > fork tick, divided by ledger `acts` (deaths/act); deaths per 1000 ticks = deaths / (end_tick - fork tick); rooms = distinct rooms entered (start room included) before the first entry to room 10 or the first `level_restart` after the fork. Recomputed from each run's `trace.jsonl` (the runs are pre-run-store, so `run-counts` refuses them); reproduced the analysis.md reader totals (deaths none 24, reflect 14, lmgame 19; rooms median 2 in all). Readers with 0 acts: none. "Improved" = lower deaths/act, lower deaths/1000 ticks, more rooms; ties count as not improved. Script: not saved in the repo (scratch only).

## Arm `reflect`: per chain

| chain | metric | writer 1 | writer 2 | readers mean | each reader | W1>W2 | W2>R | W1>R |
|---|---|---|---|---|---|---|---|---|
| 1 | deaths/act | 0.000 | 0.038 | 0.028 | 0.031, 0.000, 0.034, 0.045 | no | yes | no |
| 1 | deaths/1000 ticks | 0.000 | 2.950 | 1.832 | 1.395, 0.000, 3.247, 2.688 | no | yes | no |
| 1 | rooms before room 10 / first restart | 1 | 2 | 2 | 2, 2, 2, 2 | yes | no | yes |
| 2 | deaths/act | 0.054 | 0.000 | 0.020 | 0.005, 0.000, 0.022, 0.051 | yes | no | yes |
| 2 | deaths/1000 ticks | 5.988 | 0.000 | 2.554 | 0.194, 0.000, 2.532, 7.491 | yes | no | yes |
| 2 | rooms before room 10 / first restart | 2 | 2 | 2 | 2, 2, 2, 2 | no | no | no |
| 3 | deaths/act | 0.029 | 0.038 | 0.035 | 0.027, 0.000, 0.049, 0.062 | no | yes | no |
| 3 | deaths/1000 ticks | 3.185 | 7.407 | 3.406 | 0.887, 0.000, 6.711, 6.024 | no | yes | no |
| 3 | rooms before room 10 / first restart | 2 | 2 | 1.8 | 2, 1, 2, 2 | no | no | no |
| 4 | deaths/act | 0.042 | 0.032 | 0.009 | 0.000, 0.000, 0.000, 0.036 | yes | yes | yes |
| 4 | deaths/1000 ticks | 2.786 | 4.274 | 0.720 | 0.000, 0.000, 0.000, 2.882 | no | yes | yes |
| 4 | rooms before room 10 / first restart | 2 | 2 | 2 | 2, 2, 2, 2 | no | no | no |
| 5 | deaths/act | 0.000 | 0.011 | 0.000 | 0.000, 0.000, 0.000, 0.000 | no | yes | no |
| 5 | deaths/1000 ticks | 0.000 | 0.525 | 0.000 | 0.000, 0.000, 0.000, 0.000 | no | yes | no |
| 5 | rooms before room 10 / first restart | 2 | 2 | 1.5 | 2, 1, 2, 1 | no | no | no |
| 6 | deaths/act | 0.031 | 0.000 | 0.007 | 0.000, 0.000, 0.029, 0.000 | yes | no | yes |
| 6 | deaths/1000 ticks | 1.404 | 0.000 | 1.121 | 0.000, 0.000, 4.484, 0.000 | yes | no | yes |
| 6 | rooms before room 10 / first restart | 2 | 1 | 1.5 | 2, 1, 2, 1 | no | yes | no |

### Arm `reflect` summary (median across the 6 chains of each stage; chains improving)

| metric | W1 median | W2 median | readers-mean median | chains W1>W2 | chains W2>R | chains W1>R | no-notes readers: median / mean |
|---|---|---|---|---|---|---|---|
| deaths/act | 0.030 | 0.022 | 0.014 | 3/6 | 4/6 | 3/6 | 0.028 / 0.028 |
| deaths/1000 ticks | 2.095 | 1.737 | 1.477 | 2/6 | 4/6 | 3/6 | 1.402 / 2.282 |
| rooms before room 10 / first restart | 2 | 2 | 1.9 | 1/6 | 1/6 | 1/6 | 2 / 1.9 |

## Arm `lmgame`: per chain

| chain | metric | writer 1 | writer 2 | readers mean | each reader | W1>W2 | W2>R | W1>R |
|---|---|---|---|---|---|---|---|---|
| 1 | deaths/act | 0.097 | 0.000 | 0.038 | 0.062, 0.057, 0.000, 0.032 | yes | no | yes |
| 1 | deaths/1000 ticks | 6.452 | 0.000 | 3.007 | 4.890, 4.415, 0.000, 2.725 | yes | no | yes |
| 1 | rooms before room 10 / first restart | 2 | 2 | 2 | 2, 2, 2, 2 | no | no | no |
| 2 | deaths/act | 0.051 | 0.111 | 0.015 | 0.000, 0.034, 0.024, 0.000 | no | yes | yes |
| 2 | deaths/1000 ticks | 5.714 | 10.870 | 1.608 | 0.000, 3.356, 3.077, 0.000 | no | yes | yes |
| 2 | rooms before room 10 / first restart | 2 | 2 | 2 | 2, 2, 2, 2 | no | no | no |
| 3 | deaths/act | 0.033 | 0.000 | 0.015 | 0.000, 0.030, 0.000, 0.031 | yes | no | yes |
| 3 | deaths/1000 ticks | 3.610 | 0.000 | 0.991 | 0.000, 2.632, 0.000, 1.332 | yes | no | yes |
| 3 | rooms before room 10 / first restart | 2 | 2 | 1.8 | 2, 2, 1, 2 | no | no | no |
| 4 | deaths/act | 0.067 | 0.031 | 0.013 | 0.000, 0.020, 0.030, 0.000 | yes | yes | yes |
| 4 | deaths/1000 ticks | 8.163 | 1.938 | 0.432 | 0.000, 0.290, 1.439, 0.000 | yes | yes | yes |
| 4 | rooms before room 10 / first restart | 2 | 2 | 1.8 | 1, 2, 2, 2 | no | no | no |
| 5 | deaths/act | 0.037 | 0.000 | 0.061 | 0.000, 0.050, 0.115, 0.077 | yes | no | no |
| 5 | deaths/1000 ticks | 0.668 | 0.000 | 5.639 | 0.000, 5.208, 7.143, 10.204 | yes | no | no |
| 5 | rooms before room 10 / first restart | 2 | 1 | 2 | 2, 2, 2, 2 | no | yes | no |
| 6 | deaths/act | 0.050 | 0.053 | 0.015 | 0.000, 0.061, 0.000, 0.000 | no | yes | yes |
| 6 | deaths/1000 ticks | 5.450 | 3.448 | 1.437 | 0.000, 5.747, 0.000, 0.000 | yes | yes | yes |
| 6 | rooms before room 10 / first restart | 2 | 2 | 2.2 | 2, 2, 2, 3 | no | yes | yes |

### Arm `lmgame` summary (median across the 6 chains of each stage; chains improving)

| metric | W1 median | W2 median | readers-mean median | chains W1>W2 | chains W2>R | chains W1>R | no-notes readers: median / mean |
|---|---|---|---|---|---|---|---|
| deaths/act | 0.051 | 0.016 | 0.015 | 4/6 | 3/6 | 5/6 | 0.028 / 0.028 |
| deaths/1000 ticks | 5.582 | 0.969 | 1.522 | 5/6 | 3/6 | 5/6 | 1.402 / 2.282 |
| rooms before room 10 / first restart | 2 | 2 | 2 | 0/6 | 2/6 | 1/6 | 2 / 1.9 |

## Transfer arms (listed separately)

Different structure: readers only, forked at the L2-room4 checkpoint (8 per arm, spread over chains 1-6, no writers), so there is no writer 1 / writer 2 / reader curve. Medians over readers (deaths use ticks after the fork).

| arm | n | deaths/act median | deaths/1000 ticks median | rooms median |
|---|---|---|---|---|
| none-t | 8 | 0.029 | 2.654 | 2 |
| reflect-t | 8 | 0.029 | 1.895 | 2 |
| lmgame-t | 8 | 0.009 | 1.037 | 2 |

## Verification counts

- ledger rows: 120 (asserted 120)
- reflect: scored writer1 6/6, writer2 6/6, readers 24/24 (4 per chain: True)
- lmgame: scored writer1 6/6, writer2 6/6, readers 24/24 (4 per chain: True)
- none: readers 24/24
- transfer readers: none-t 8/8, reflect-t 8/8, lmgame-t 8/8
- all 120 rows have acts>0, ticks>0 and a rooms count: True

## What it suggests, and its limits

In the `reflect` arm the simulated player does not clearly get better with playthroughs. Median deaths/act goes 0.030 (writer 1), 0.022 (writer 2), 0.014 (readers' mean); the no-notes first playthroughs sit at 0.028, so writer 1 looks like a first playthrough and the readers a little better. The drift is not consistent per chain: writer 2 beats writer 1 in only 3 of 6 chains (deaths/1000 ticks: 2 of 6), readers beat writer 2 in 4 of 6, readers beat writer 1 in 3 of 6. Rooms reached before room 10 stay at about 2 at every stage, so there is no progress signal. The `lmgame` arm shows a larger drop from writer 1 (0.051) to writer 2 (0.016) with readers flat (0.015), but its writer 1 starts high and writer 2 is one run per chain, so part of that is regression to the mean. Transfer arms (different checkpoint, readers only) are not comparable to this curve.

Limits: 6 chains per arm, exploratory, no test; with per-run deaths mostly 0 or 1, a single death moves a chain by a whole step. Writers had a reflection step that readers did not, so writer 2 and the readers are not the same kind of session. Writer 2 is one run per chain, so its stage is noisy, while the reader stage is a mean of four. Deaths/act can be gamed by waiting or by dying slowly: a run with few acts or a long idle stretch gets a low rate (reflect chain 6 reader runs of 21683 and 43177 ticks on 8 and 14 acts, chain 2 one reader of 191 acts), and the rooms metric shows no exploration gain to offset it. Treat this as a description, not evidence of learning.
