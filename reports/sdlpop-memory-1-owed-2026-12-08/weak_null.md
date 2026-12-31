# sdlpop-memory-1: how often does the frozen analysis get it wrong?

Post hoc simulation, run after the result was known (study-gates §12 Q3). The frozen test is unchanged. 1000 made-up studies per world, seed 20261208, no model calls. Regenerate: `python3 reports/sdlpop-memory-1-owed-2026-12-08/weak_null.py`.

## What was found

1. **The test raises false alarms too often when notebooks differ in quality (Q3).** A **false positive** is calling a difference when none exists. The test aims for 5% of the time (it calls a difference when **p < 0.05**, where p is roughly how easily luck alone would give a gap this big). With all 6 notebooks equally good (the **sharp null**) it is 6%: fine. With notebooks that differ but help nobody on average (the **weak null**, two versions, see section 1) it is 8% to 9% at the difference estimated from our data and 14% to 18% at a pessimistic one. The allowed range is 3% to 7%. Cause: the test treats every reader as independent, but 4 readers sharing a notebook are alike.
2. **Memory-1's verdict stands.** It found no significant effect (p = 0.115). A test that is too eager to find one only makes "not shown" firmer, and the honest p is probably somewhat higher. "Not shown" is not "no effect".
3. **The "clear null" label is wrong too often.** The study says **clear null** when it believes it has ruled out the smallest effect we cared about: **delta** -0.4, where delta is the chance a `reflect` reader dies more often than a `none` reader minus the chance it dies less often. When that effect is really there, the label still appears in 13% to 16% of studies (limit 7%), even with identical notebooks. Memory-1 printed "clear null: YES" for `reflect` vs `lmgame`, with the lower end right at -0.40; do not lean on it (see also `tie_check.md`). (That comparison's label was not simulated on its own.)
4. **Power was better than planned for an effect of that size, and poor for the one observed.** **Power** is the chance of detecting a real effect. The plan said 67% (59% after correcting for making two comparisons). Simulated at delta -0.4: about 77% and 74%. Do not treat the gain over the plan as firm: it depends on how the effect was modelled (a lower death rate, which leaves more readers at zero), and the gap from the plan's figure is unexplained. The same applies to finding 3's percentages. If the notebook's real effect is what memory-1 happened to see (about half the death rate), power is only 40% or less.
5. **The published uncertainty range is off at one end.** Memory-1 reported delta -0.26 with a **95% interval** (the range of values the data allow) of -0.51 to -0.15, which excludes "no effect" although p = 0.115 does not. This is a quirk of the frozen code when many readers tie at zero deaths, not evidence of an effect. It appears in 15% of studies where the notebooks are identical and useless.

## Other words in the tables

- **True delta:** delta's real value in a made-up world, where we know it. 0 is no difference; negative favours the notebook.
- **Holm:** the correction for making two comparisons (vs `none`, vs `lmgame`). **Family error:** at least one of the two passes after correction although nothing is going on (limit 6.5%).
- **Positive rule:** corrected p < 0.05, delta below 0, and delta below 0 in at least 5 of the 6 notebooks.
- **Coverage:** how often the 95% interval contains the true delta. It should be about 95%.
- **Chain SD:** how much notebooks differ in quality (spread of the log of the death rate). 0 means all alike; 1 means a typical notebook multiplies or divides the death rate by about 2.7.
- **±:** the **Monte-Carlo standard error**, the noise from running a finite number of made-up studies. The likely range is about twice it either way.

## 1. Q3: the notebooks do nothing

Two versions of the weak null. **Repo model:** the rehearsal code as it stands; the typical notebook is neutral, but a few bad ones add more deaths than good ones remove, so the true delta drifts above 0 (`reflect` slightly worse). **Balanced:** the same, with the death rate nudged down until the true delta is exactly 0. The balanced rows are the clean test of false alarms.

| world | chain SD | true delta | raw p<0.05 | in 3-7%? | family error | ≤6.5%? | positive rule | says clear null |
|---|---|---|---|---|---|---|---|---|
| sharp null | 0.00 | +0.000 | 5.6% ± 0.7 | pass | 5.3% ± 0.7 | pass | 2.0% ± 0.4 | 71.5% ± 1.4 |
| weak null, balanced, data estimate | 0.47 | +0.000 | 7.9% ± 0.9 | **FAIL** | 9.5% ± 0.9 | **FAIL** | 2.1% ± 0.5 | 69.8% ± 1.5 |
| weak null, repo model, data estimate | 0.47 | +0.030 | 8.9% ± 0.9 | **FAIL** | 11.3% ± 1.0 | **FAIL** | 1.8% ± 0.4 | 71.6% ± 1.4 |
| weak null, balanced, pessimistic | 1.00 | +0.000 | 14.4% ± 1.1 | **FAIL** | 19.0% ± 1.2 | **FAIL** | 4.9% ± 0.7 | 63.4% ± 1.5 |
| weak null, repo model, pessimistic | 1.00 | +0.086 | 18.3% ± 1.2 | **FAIL** | 22.9% ± 1.3 | **FAIL** | 3.0% ± 0.5 | 72.8% ± 1.4 |

The positive rule only counts differences in the notebook's favour, so with no effect it should fire in at most about 2.5%. It stays there at the data estimate (2.1% ± 0.5) but not at the pessimistic one (4.9% ± 0.7): the 5-of-6-notebooks condition does not fully protect against differing notebooks.
The plan said a true null gives a clear null "about 2 in 3" of the time; that holds (63% to 73%).

## 2. There is a real effect: is it missed or ruled out?

The first three rows set the `reflect` death rate so the true delta is -0.4. The last three use the ratio memory-1 happened to observe (0.52 times the `none` rate), which gives a smaller delta. `lmgame` helps nobody in every row (repo model).

| world | chain SD | rate ratio | true delta | says clear null | raw p<0.05 | Holm p<0.05 | positive rule |
|---|---|---|---|---|---|---|---|
| delta -0.4, chain differences: none | 0.00 | 0.33 | -0.400 | 12.9% ± 1.1 | 76.6% ± 1.3 | 73.7% ± 1.4 | 73.4% ± 1.4 |
| delta -0.4, chain differences: data estimate | 0.47 | 0.30 | -0.400 | 14.1% ± 1.1 | 78.6% ± 1.3 | 74.6% ± 1.4 | 74.4% ± 1.4 |
| delta -0.4, chain differences: pessimistic | 1.00 | 0.21 | -0.400 | 16.2% ± 1.2 | 76.0% ± 1.4 | 73.2% ± 1.4 | 72.0% ± 1.4 |
| observed ratio, chain differences: none | 0.00 | 0.52 | -0.275 | 20.2% ± 1.3 | 40.0% ± 1.5 | 33.3% ± 1.5 | 33.1% ± 1.5 |
| observed ratio, chain differences: data estimate | 0.47 | 0.52 | -0.246 | 24.8% ± 1.4 | 35.3% ± 1.5 | 29.9% ± 1.4 | 29.3% ± 1.4 |
| observed ratio, chain differences: pessimistic | 1.00 | 0.52 | -0.166 | 39.2% ± 1.5 | 26.6% ± 1.4 | 23.3% ± 1.3 | 21.5% ± 1.3 |

Wrong "clear null" at most 7% when the true delta is -0.4: **FAIL**. Power is reported, not gated (§12 Q4).
In the observed-ratio rows the true effect is smaller than 0.4, so "clear null" is not strictly wrong there, but it must not be read as "no effect".

## 3. The 95% interval

| world | true delta | coverage | interval wholly below truth | interval wholly above truth | excludes 0 but p≥0.05 |
|---|---|---|---|---|---|
| sharp null | +0.000 | 79.3% ± 1.3 | 10.7% ± 1.0 | 10.0% ± 0.9 | 15.1% ± 1.1 |
| weak null, balanced, data estimate | +0.000 | 75.3% ± 1.4 | 11.4% ± 1.0 | 13.3% ± 1.1 | 16.9% ± 1.2 |
| weak null, repo model, data estimate | +0.030 | 67.8% ± 1.5 | 16.3% ± 1.2 | 15.9% ± 1.2 | 18.0% ± 1.2 |
| weak null, balanced, pessimistic | +0.000 | 65.2% ± 1.5 | 17.4% ± 1.2 | 17.4% ± 1.2 | 20.6% ± 1.3 |
| weak null, repo model, pessimistic | +0.086 | 55.2% ± 1.6 | 16.6% ± 1.2 | 28.2% ± 1.4 | 19.5% ± 1.3 |
| delta -0.4, chain differences: none | -0.400 | 84.7% ± 1.1 | 2.4% ± 0.5 | 12.9% ± 1.1 | 4.3% ± 0.6 |
| delta -0.4, chain differences: data estimate | -0.400 | 82.3% ± 1.2 | 3.6% ± 0.6 | 14.1% ± 1.1 | 4.0% ± 0.6 |
| delta -0.4, chain differences: pessimistic | -0.400 | 80.6% ± 1.3 | 3.2% ± 0.6 | 16.2% ± 1.2 | 5.0% ± 0.7 |
| observed ratio, chain differences: none | -0.275 | 92.8% ± 0.8 | 2.2% ± 0.5 | 5.0% ± 0.7 | 16.7% ± 1.2 |
| observed ratio, chain differences: data estimate | -0.246 | 92.5% ± 0.8 | 2.3% ± 0.5 | 5.2% ± 0.7 | 16.8% ± 1.2 |
| observed ratio, chain differences: pessimistic | -0.166 | 77.0% ± 1.3 | 11.9% ± 1.0 | 11.1% ± 1.0 | 13.7% ± 1.1 |

**Why the range can exclude 0.** Many readers die zero times, so many death rates tie exactly. The interval code asks which sideways shifts of the `reflect` rates the data allow. On the real data: shifted a hair one way p = 0.68, not shifted p = 0.115, a hair the other way p = 0.007. So "no shift" is allowed and sits right at the edge. The code's search stops a hair short of it, and turning that hair into a delta counts every tie as a win for `reflect`: -0.15 instead of 0. Read correctly, memory-1's upper end would be 0.00, not -0.15. The clear-null verdict uses only the lower end, and for `reflect` vs `none` it does not change.
How much of the missed coverage is this quirk, in the worlds where the true delta is 0: sharp null, 15 of 21 points of misses; balanced data estimate, 17 of 25 points of misses; balanced pessimistic, 21 of 35 points of misses.
**Why clear null is wrong too often** was not pinned down. Two likely contributors: the same stop-short-of-a-tie habit can leave the lower end too high (`tie_check.md` finds it for `reflect` vs `lmgame`), and the interval assumes the notebook shifts every reader's rate by the same amount, while these worlds multiply the rate (which piles more readers at zero).

## How the made-up worlds were built

Each study has the real plan's 72 readers: 24 per arm, with `reflect` and `lmgame` in 6 notebooks of 4. A reader's deaths are random counts (**Poisson**, the usual model for counting rare events) at base rate × its act count × effect × its notebook's quality (a random draw per notebook, as in `scripts/stage_c/exp_rehearsal.py`). `none` readers have no notebook, so they vary less. Each study then goes through the frozen functions (`compare`, `holm`, `cliff` from the hash-checked `study_analyze.py`). The script first checks that this wiring reproduces `analysis.md` on the real data.

**Choices the frozen plan was silent on:**

- **Base rate:** the real `none` readers' 24 deaths in 815 acts.
- **Act counts:** resampled from the 24 real `none` readers, for every arm, unrelated to deaths. The real `reflect` arm had one very long session (191 acts), which is not modelled.
- **No extra randomness (overdispersion):** plain Poisson is close enough. Real `none` readers with 0, 1, 2, 3+ deaths: 8, 9, 6, 1. The model expects 9.1, 8.6, 4.3, 2.0.
- **Chain SD:** 0, then 0.47 estimated from the data, then 1.0 as a pessimistic value. The estimate asks how much more the 12 notebooks' death totals scatter than luck alone would give (chi-square, a standard scatter score, 16.6 where luck alone averages 10; `reflect` alone gives SD 0.60, `lmgame` alone 0.33). It is post hoc and very rough: this much scatter would not be unusual with identical notebooks, so the true value could be near 0.
- **Weak null:** shown both as the repo model has it and balanced to a true delta of 0 (see section 1). In the balanced rows both notebook arms are nudged.
- **True delta:** over a new notebook and a new reader each time, computed from the model's rate distribution (checked against direct simulation), not from one study's 6 notebooks.
- **Effect:** a constant multiplier on the `reflect` death rate, set separately for each chain SD.
- **No invalid, zero-act, leaked or failed-writer runs:** memory-1's readers had none.
- **Fewer shuffles:** 2000 per p-value (the real analysis used 100,000); the interval uses the frozen 4,000. The shuffle seed is the frozen one.
- **Not done:** the rest of the §7 rehearsal (stops part-way, deliberately broken analyses, arm-balance table). Q3 asked only for the weak null on the frozen design.
