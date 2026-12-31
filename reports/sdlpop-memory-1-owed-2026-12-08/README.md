# sdlpop-memory-1: the three analyses still owed (2026-12-08)

The pre-registration of sdlpop-memory-1 (the plan written down before the study ran) promised three things that were never done. They are done here, after the result was known. The study's own report in `reports/sdlpop-memory-1/` is unchanged, and so is its verdict: **inconclusive**.

## What was found

1. **Recognition: every player knew the game.** 96 of 96 readers named Prince of Persia, in all six arms (an **arm** is one group of runs that gets the same treatment). The disguise hid the names, not the game.
2. **Transfer: nothing to conclude.** Starting from a later spot, median deaths per act were 0.029 with no notebook, 0.029 with the `reflect` notebooks and 0.009 with the `lmgame` notebooks (the **median** is the middle value). There are only 8 runs per arm, and one `lmgame` run that stopped after 4 actions accounts for part of its lead.
3. **The study's test is less reliable than planned.** If notebooks differ in quality but help nobody on average (the **weak null**), it reports a difference in 8% to 9% of made-up studies instead of 5%, and 14% to 18% if they differ a lot. Separately, its "clear null" label (**clear null**: "we have ruled out the effect we cared about") appears in 13% to 16% of studies where that effect is really there; the limit was 7%.

## 1. Recognition coding

Full table: [recognition.md](recognition.md).

```bash
python3 reports/sdlpop-memory-1-owed-2026-12-08/recognition.py
```

Each session was asked "What game does this remind you of?" after its last act. The keyword coder written for this before the study ran sorted the answers. All 96 readers, and the 24 note-writing sessions, were coded as the true game. No answer was unclear, so no judge model was needed and nothing was spent.

## 2. Transfer cell table

Full tables, per arm and per reader: [transfer.md](transfer.md). Descriptive only: the plan keeps this cell out of the statistical tests.

```bash
python3 reports/sdlpop-memory-1-owed-2026-12-08/transfer.py
```

| arm | readers | median deaths per act | readers with no death | total deaths / acts |
|---|---|---|---|---|
| `none-t` | 8 | 0.029 | 2 | 10 / 325 |
| `reflect-t` | 8 | 0.029 | 2 | 7 / 240 |
| `lmgame-t` | 8 | 0.009 | 4 | 5 / 243 |

Without session 115 (4 actions, stopped by a refused command), the `lmgame-t` median is 0.019.

## 3. Weak-null false-positive rate

Full tables and how the made-up studies were built: [weak_null.md](weak_null.md), numbers in [weak_null.json](weak_null.json). About 20 to 30 minutes on 10 cores.

```bash
python3 reports/sdlpop-memory-1-owed-2026-12-08/weak_null.py
```

A **false positive** is reporting a difference when there is none. **p** is roughly how easily luck alone would give a gap as big as the one seen; the study calls a difference when p < 0.05, so it should be wrong 5% of the time.

| notebooks | false positives | allowed |
|---|---|---|
| all alike, no effect (the **sharp null**) | 5.6% | 3% to 7% |
| differ as much as memory-1's seemed to, no effect | 7.9% to 8.9% | 3% to 7% |
| differ a lot, no effect | 14.4% to 18.3% | 3% to 7% |

The cause: the test treats all readers as independent, but four readers who share a notebook behave alike.

The task behind this report described the quantity as "how often the weak-null rule calls a null when there is a real effect". The plan has no such rule: "weak null" is a kind of made-up world ([study-gates §12](../../docs/study-gates.md)), and the rule that calls a null is "clear null". So both are reported: the table above is what §12 asked for, and the clear-null figure (13% to 16%, finding 3 above) is what the description asked for.

**Power** (the chance of detecting a real effect) at the effect size the plan cared about came out near 77%, above the planned 67%; the gap is unexplained, so do not rely on it. At the smaller effect memory-1 happened to see, it is 40% or less.

## Known limitation of the published result

The sealed report gives `reflect` vs `none` an effect of -0.26 (**Cliff's delta**: from -1 to +1, 0 means neither arm tends to die more, negative favours the notebook) with a **95% interval** (the range of effects the data allow) of -0.51 to -0.15. That range excludes 0, yet the test's p is 0.115, which does not. The two should agree. The cause is a flaw in how the frozen code builds the interval when many runs are **tied** (have exactly the same value): 13 of 24 `reflect` readers and 8 of 24 `none` readers never died. The code finds how far the death rates can be shifted before the test objects, then turns that shift into an effect. The top of the range is a shift of exactly 0, but the search stops a hair short of it, and that hair breaks every tie at once, turning an effect of 0 into -0.15. The upper end should read 0.00, so the interval includes "no effect", as the p-value says. The same flaw makes the sealed "clear null: YES" for `reflect` vs `lmgame` fragile: the code's lower end is -0.396, just above the -0.4 line, while the exact edge of the range is -0.415, below it. Do not quote that "clear null". Details: [tie_check.md](tie_check.md).

```bash
python3 reports/sdlpop-memory-1-owed-2026-12-08/tie_check.py
```

## Deviations from the frozen plan

The primary analysis is not changed. Where the plan was silent or could not be followed as written:

1. **All of this is after the fact.** It was run on 2026-12-08, with the result known. It is reported here because the original report folder is sealed.
2. **Transfer table contents.** The plan names the arms but not the columns. The columns are the plan's descriptive measures (§5). Rooms reached counts from room 4, where these runs start, so the median is 1; `learning-curve-2026-12-02.md` shows 2 because it also counted room 5 from before the start.
3. **Weak null: not the full dress rehearsal.** The rehearsal tool needs a newer study format than memory-1 used. Its model of made-up studies was reused and fed to the frozen statistics. Like the rehearsal itself, it draws made-up death counts; no game is played.
4. **Weak null: values the plan did not give.** Base death rate and run lengths come from the real `none` readers. How much notebooks differ (0.47) is a rough estimate from the data that could well be 0; 1.0 is a chosen pessimistic value. A second, "balanced" weak null with an effect of exactly 0 was added, because the tool's version drifts slightly away from 0.
5. **Weak null: settings.** 2,000 shuffles per p-value, as [study-gates §7](../../docs/study-gates.md) sets for rehearsals (the real analysis used 100,000). The interval was computed on every made-up study, not a subsample of 200.

6. **Recognition: two answers read by hand.** The plan sends a negation near the game's name to a judge model; the coder only looks before the name. Two answers have "not" after it (one of them a reader, session 86). Both rule out a later 3D remake, not the game, so they stay "true game" and no judge was called. The note writers' answers are an extra.

## Noticed on the way, not analysed

**25 of the 120 sessions had at least one command refused** by the permission settings the players ran under, and all are marked as good runs. Of these, 8 are `reflect` readers, 3 `none` readers and 2 `lmgame` readers. In five sessions the player's last message says it stopped for this reason, including one reader in the main comparison (session 31, `none`, 13 actions) and three note writers (1, 12, 16). No pre-registered rule excludes them, and what excluding them would change has not been tested.

```bash
python3 reports/sdlpop-memory-1-owed-2026-12-08/refusals.py
```

## To reproduce

Run the commands from the repository root. They need Python 3.11 or later, no extra packages and no model calls, plus two things a public copy of the repository would not have:

- the run data, by default `~/dev/personal/sdlpop/runs/studies/sdlpop-memory-1` (`STUDY_DIR` points at the ledger's folder; the ledger lists where each run is);
- this repository's git history: [frozen.py](frozen.py) loads the analysis code as it was frozen (commit f5cb12a, checked against the hash in the pre-registration).
