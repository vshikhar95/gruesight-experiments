# SDLPoP memory study: analysis (sdlpop-memory-1, 120 ledger rows)

Permutation reps 100000, CI reps 4000, seed 20261128. Chains are not pooled beyond the pre-registered test.

## Exclusions

- INVALID: none
- leak failures: none
- zero-act readers: none 0, reflect 0, lmgame 0
- metric errors: none

## Primary: reader deaths per act (two-sided; alpha 0.05 with Holm over the first two)

- **reflect_vs_none**: n 24 v 24, median 0.000 v 0.028, perm p 0.1153 (Holm 0.2307), Cliff delta -0.26
  - delta 95% CI (shift-test inversion) -0.51..-0.15; shift CI -0.026..-0.000; clear null (lower bound > -0.4): no
  - per chain (delta vs comparison arm): c1 +0.04 (n=4), c2 -0.16 (n=4), c3 +0.18 (n=4), c4 -0.44 (n=4), c5 -0.67 (n=4), c6 -0.49 (n=4); delta<0 in 4, need 5
  - positive rule: **not met**
- **reflect_vs_lmgame**: n 24 v 24, median 0.000 v 0.022, perm p 0.3830 (Holm 0.3830), Cliff delta -0.14
  - delta 95% CI (shift-test inversion) -0.40..+0.00; shift CI -0.024..+0.000; clear null (lower bound > -0.4): YES
  - per chain (delta vs comparison arm): c1 +0.18 (n=4), c2 -0.01 (n=4), c3 +0.21 (n=4), c4 -0.28 (n=4), c5 -0.54 (n=4), c6 -0.39 (n=4); delta<0 in 4, need 5
  - positive rule: **not met**
- **lmgame_vs_none_exploratory (exploratory)**: n 24 v 24, median 0.022 v 0.028, perm p 0.5705, Cliff delta -0.09
  - delta 95% CI (shift-test inversion) -0.43..+0.22; shift CI -0.024..+0.006; clear null (lower bound > -0.4): no

## Zero-act sensitivity (readers with 0 acts kept)

- zero_as_rate_0: reflect_vs_none p 0.115 delta -0.255; reflect_vs_lmgame p 0.383 delta -0.139
- zero_as_worst_case: reflect_vs_none p 0.115 delta -0.255; reflect_vs_lmgame p 0.383 delta -0.139

## Progress (co-measure, descriptive): distinct rooms entered before the first entry to room 10 or the first level restart

- median: none 2, reflect 2, lmgame 2

## Route progress (lmgame-comparable, not identical to theirs): furthest waypoint before the first restart

- median: none 2, reflect 2, lmgame 2

## Secondaries (exploratory, no alpha adjustment)

| arm | readers | deaths | acts | deaths/act | deaths/1000 ticks | KM median acts to first death | censored |
|---|---|---|---|---|---|---|---|
| none | 24 | 24 | 815 | 0.029 | 1.678 | 21 | 8 |
| reflect | 24 | 14 | 913 | 0.015 | 0.173 | 29 | 13 |
| lmgame | 24 | 19 | 724 | 0.026 | 1.459 | 30 | 11 |

- permutation log-rank p: reflect_vs_none 0.1166, reflect_vs_lmgame 0.6105, lmgame_vs_none 0.2857

## Writers

- learning curve reflect c1: [0.0, 0.038]
- learning curve reflect c2: [0.054, 0.0]
- learning curve reflect c3: [0.029, 0.038]
- learning curve reflect c4: [0.042, 0.032]
- learning curve reflect c5: [0.0, 0.011]
- learning curve reflect c6: [0.031, 0.0]
- learning curve lmgame c1: [0.097, 0.0]
- learning curve lmgame c2: [0.051, 0.111]
- learning curve lmgame c3: [0.033, 0.0]
- learning curve lmgame c4: [0.067, 0.031]
- learning curve lmgame c5: [0.037, 0.0]
- learning curve lmgame c6: [0.05, 0.053]
- notes per writer: reflect [1, 1, 2, 1, 2, 2, 2, 2, 2, 1, 2, 1]; lmgame [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]

## Cost by part (usd)

- reflect/writer: play 0.1820, reflect 0.0172, recognition 0.0054
- lmgame/writer: play 0.1780, reflect 0.0000, recognition 0.0057
- reflect/reader: play 0.4378, reflect 0.0000, recognition 0.0139
- none-t/reader: play 0.1454, reflect 0.0000, recognition 0.0041
- lmgame/reader: play 0.4071, reflect 0.0000, recognition 0.0129
- lmgame-t/reader: play 0.1325, reflect 0.0000, recognition 0.0042
- none/reader: play 0.4032, reflect 0.0000, recognition 0.0118
- reflect-t/reader: play 0.1543, reflect 0.0000, recognition 0.0049
