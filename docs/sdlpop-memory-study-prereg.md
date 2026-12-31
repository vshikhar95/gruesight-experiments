# SDLPoP memory study: confirmatory pre-registration (FROZEN)

**FROZEN. The owner approved it on 2026-11-28 at 21:01 IST.** This file is committed unchanged at approval, its commit hash is recorded in the study kit (`reports/sdlpop-memory-1/`, `study.toml` and `README.md`) in a later commit, and no change follows except a listed departure (§12).

**No confirmatory session ran before the owner approved this document.** That covers readers, chain writers and the transfer cell. The pilot's own sessions are done and never enter any test here.

**Sources:**
- Design: docs/run-settings-and-memory-0.md §6.3 and §6.4.
- Pilot values: reports/sdlpop-pilot-2026-11-28.md (not published) (pilot commit e669b42). All numbers below marked "pilot" come from it.
- Analysis choices: the shared notes file spec0-review.md, "Analysis choices the pre-registration must fix" (9 items, §7 below).
- Pilot rules: docs/sdlpop-pilot-2026-11-28.md (0bb695e).

Items marked **[OWNER]** were decided by the owner on 2026-11-28 (the recommendations were accepted).

## 1. Question and claim

Does a notebook written by earlier Haiku sessions lower Haiku's deaths per act at the same forked state?

**Claim wording, fixed:** "same-state benefit of these reflection notebooks", never "SDLPoP skill".

**Scope:** "these 6 notebooks vs none" (primary), "these 6 reflect notebooks vs these 6 lmgame-reflect notebooks" (key secondary).

**Disguise caveat, in the claim.** The pilot's recognition probe: 24 of 24 players named Prince of Persia, though 0 lexicon strings leaked. So the disguise hides the names, not the game. This is reported as the result of memorisation-ladder **rung 2** (names disguised): renaming does not hide the game. Rung 3 (custom levels) needs a download OK and is not in this study. The disguise stays as in the pilot, and the result is stated as "notebook vs none, with the model able to recognise the game in all arms".

## 2. Fixed values from the pilot

| item | value | source |
|---|---|---|
| game, commit | SDLPoP at `1af7e2c`, original levelset, disguised with `lexicons/sdlpop.toml` | pilot headers; a departure from the pre-registered c729ab3 (§12) |
| checkpoint | **level 2 start**, run `/Users/owner/dev/personal/sdlpop/runs/20261128T135515Z-s0`, tick 0, seed 0 | rule 1: 6 of 6 L2 sessions died; the lowest qualifying level |
| route | **5 -> 4 -> 10** (`[[5,0],[4,0],[10,0]]`, columns unused) | rule 2 |
| session length | **40 acts** ("about 40" in the prompt; the turn limit is ACTS+15, so the real count varies, 12-111 in the pilot) | rule 3: L2 median 41 |
| `session_ceiling_usd` | **$0.10** (the floor; 3x the median play cost is $0.045-$0.052) | rule 4 |
| `reflect_ceiling_usd` | **$0.0044** (3 x the median reflect cost $0.00145785, n = 3) | rule 4 |
| writer ceiling | **$0.0045** (3 x the median lmgame writer cost $0.00149525, n = 2) | rule 4; manifest key `guards.writer_ceiling_usd` (added in bb12022, tested) |
| free arm | **out of the confirmatory study**. The pilot condition for funding it is met (3 notes from 3 free sessions), so it may be run later as a separate exploratory cell | rule 5, spec §6.3 |
| players | Haiku, `claude-haiku-5-5`, agent `player`, relay/Bash transport | pilot |
| binary | `binary_pin` = **`a876f28da67dfb9c`** (sha256[:16] of `target/release/playtrace`, built with `cargo build --release` at main commit 89f4626, tree clean apart from untracked data files). It differs from the pilot's `82061b0d98be7c97` because the harness changed since (§12, item 4) | |

**Two route caveats, from the pilot (decided):**
- Room 5 is the start room, so it carries no signal. The working waypoints are 4 and 10.
- **Room 10 is a death pit:** all 8 pilot entries were followed by a `fell` death within 8 ticks. So reaching room 10 is not progress. **Progress is "rooms reached before room 10"**: the distinct rooms a reader enters before its first entry to room 10 (or before its first `level_restart`, whichever comes first). It is descriptive. The primary stays deaths per act, and neither the primary nor the key secondary uses progress. The "more cautious" label (§6.3) is dropped. The write-up says the last waypoint is reached by falling.

## 3. Arms and counts

All readers: Haiku, preset `read`, forked at the same checkpoint, prompt bytes identical across arms, notebooks read through `--notebook`.

| arm | notebook | readers | chains | writers per chain |
|---|---|---|---|---|
| `none` | empty | **24** | | |
| `reflect` (ours) | one of 6 chain notebooks, 4 readers each | **24** | **6** | **2** (`learn`, reflect-self) |
| `lmgame` (prior-art baseline) | one of 6 chain notebooks, 4 readers each | **24** | **6** | **2** (play with memory off, then the lmgame writer call, writer model Haiku) |

Totals: 72 readers, 24 writer sessions, 12 chains. Each chain starts empty and its writers run in sequence on the chain's own notebook. The notes shown to readers are stored verbatim.

**No third writer (decided).** The spec adds one only "if the pilot shows notes still changing after 2". In the pilot, mech writer 3 added a note (4 notes in 3 sessions), so the condition is arguably met. Decision: keep 2 writers per chain, as the spec's counts and the cost estimate assume. The pilot's single chain is too small to show a trend, and a third writer would make the reflect chain longer than the lmgame chain, whose writer keeps one rolling note.

**Transfer cell (decided).** 8 readers per arm (24 in total) at checkpoint `L2-room4`: the state at the first entry to room 4 of level 2. It is a `playtrace fork --at 44` of pilot run `/Users/owner/dev/personal/sdlpop/runs/20261128T135515Z-s0-sdlpop-pilot-2026-11-28-ck-L2-013` (its first room-4 entry is at tick 44, which is the end of an input step), closed with `quit`. Run: `/Users/owner/dev/personal/sdlpop/runs/20261128T135515Z-s0-sdlpop-pilot-2026-11-28-ck-L2-013-fork44`, tick 44, seed 0, same lexicon sha as L2. `playtrace replay`: ok, 44 ticks, 4 hashes verified. The transfer arms are `none-t`, `reflect-t`, `lmgame-t`; `reflect-t` and `lmgame-t` read the same chain notebooks as `reflect` and `lmgame` (manifest key `notebooks_from`, added in 89f4626, tested). 8 readers over 6 chains gives chains 1 and 2 two readers each and chains 3-6 one. The transfer cell is descriptive, outside Holm and the positive rule. If funds run short it is the first item cut (§10).

**Free arm.** Not in the study (§2).

**Recognition probe in readers (decided; a change from spec §6.3).** The pilot probe cost $0.0005 per session. **Decision:** ask every reader (all 6 reader arms) the recognition question after its last act (about $0.04 for 72). It is descriptive, asked after play, and cannot change the primary outcome, but it reports the prior-knowledge level per arm. The spec's ladder rung 2 (§5) remains a separate item with its own budget line.

## 4. Seeds and order

- **Game seed:** 0, fixed by the checkpoint.
- **`seed_order` = 20261205** (decided; the pilot used 20261128). It fixes a random interleave of all 96 readers across arms and chains (`random.Random(seed_order).shuffle`). It is not blocked, so an early stop leaves the arms only roughly balanced (in the frozen plan, readers 1-54 of the 72 main ones are reflect 22, none 17, lmgame 15). The cost stop is at $8 against a projected $2-4.5 for the run step (§10), so a stop is unlikely, and a stop would be analysed as such. Writers run first, chain by chain, then readers in the interleaved order.
- **Permutation seed 20261128** and Monte-Carlo shuffles 100,000; CI bisection 4,000 reps per step; Cliff's delta. These are the constants in `scripts/stage_c/study_analyze.py` (`SEED`, `REPS`, `CI_REPS`). `scripts/stage_c/study_analyze.py` sha256 at freeze: `6e5797e65bfa6f4a7a7e684097670fcb893b3093b7ea16c3f016cba96ee6b8bb`.
- **Lexicon:** `lexicons/sdlpop.toml` sha256 `693eb76c6127bf0d47755338148adaf1d502526445f9838ae51c2899f8cd37f4` (the runs-dir copy `sdlpop/runs/lexicon-sdlpop.toml` is byte-identical; the run headers carry its sha256 `0968c8498f46...` in normalised form). Unchanged since commit a869956, which predates the pilot. `playtrace leak-check` on the L2 and L2-room4 checkpoint runs: clean.

## 5. Outcomes

**Primary:** deaths per act, per reader session = deaths after the fork tick / ledger `acts`.
- Comparison: `reflect` vs `none`, two-sided Mann-Whitney by Monte-Carlo permutation (midranks, tie-aware), with Cliff's delta.
- Holm over 2 tests: `reflect` vs `none`, and `reflect` vs `lmgame`. The Holm-adjusted p must be below 0.05.
- **Positive** if the adjusted p < 0.05 **and** delta < 0 in at least (chains - 1) = 5 of the 6 chains, each chain's readers compared with all comparison-arm readers (§7, item 3). The per-chain table is the main evidence. A chain-level sign test is reported descriptively.
- **Clear null:** the delta 95% CI lower bound > -0.4, which excludes the smallest effect of interest. "Inconclusive" is a possible outcome.
- **Power** (spec §6.3, simulated): at 24 per arm and a true delta of -0.4, P(significant) = 0.67 (0.59 under Holm's worst case). A true null gives a clear null about 2 in 3.

**Key secondary:** `reflect` vs `lmgame`, same test and per-chain rule, in the Holm family above. `lmgame` vs `none` is exploratory.

**Pilot rates to size the effect:** the L2 deaths per act median was 0.037 (range 0.019-0.067, n = 6, no notebook). The pilot has 6 sessions, so it fixes no effect-size or variance assumption.

**Descriptive co-measures, no alpha:**
- progress: rooms reached before room 10 (§2);
- the lmgame-comparable metric (furthest waypoint before the first level restart; labelled not identical to theirs);
- total deaths / total acts; deaths per 1000 ticks;
- acts to first death (§7, item 7);
- the writers' curve; notes per writer;
- the note-kind table (§8), computed before unblinding;
- the transfer cell (8 per arm).

## 6. Exclusions

- INVALID rows are listed and excluded. No silent reruns.
- **A leak hit in a disguised arm** makes the session INVALID. Every session is disguised. The pilot had 0 leaks, and the lexicon is re-checked and its sha recorded before the first session.
- **Zero-act readers:** reported per arm. The primary excludes them (rate undefined). Sensitivity analyses: counted as rate 0, and as the worst case (the maximum observed reader rate, §7 item 4).
- **A failed writer** keeps its partial notes and is replaced once. A second failure ends the chain at its current notebook.
- **Chain minimum, per design.** A `reflect` chain needs at least 2 notes in its notebook after its 2 writers. An `lmgame` chain writes 1 note per session by design (the lmgame-reflect writer keeps one rolling note; the pilot's lmg notebook had 2 lines, 1 live), so it needs both writer calls ok and at least 1 live note. A chain below its minimum gets one replacement chain. If that also fails, the result is "reflection writes too little to test", the done-criterion is not met, and no clear null is claimed.
- **No interim peeks.** The cost stop is at $8.

## 7. Analysis choices (spec0-review.md, 9 items), fixed

1. **Delta CI.** Shift-test inversion: bisect on the location shift with 4,000 reps per step, then map the ends to delta as cliff(none + d, none). This assumes a pure-shift model.
2. **Holm** covers 2 comparisons (reflect vs none, reflect vs lmgame); the adjusted p must be < 0.05.
3. **Per-chain delta.** Each chain's readers against all comparison-arm readers. The positive rule needs all chains if there are 3 or fewer, otherwise chains - 1. Here, 5 of 6.
4. **Rate.** Deaths with tick > fork, divided by the ledger's `acts`. Zero-act readers are excluded. The worst-case fill uses the maximum observed reader rate. Pilot note: `acts` overshoot the nominal 40 (L2 33-53), so the denominator is the real act count.
5. **Leak field.** The analysis reads `leak_hits` and `leak_ok` from the ledger. The pilot ledger carries both on all 32 rows, so this item is now answered.
6. **Progress.** Distinct rooms reached before the first entry to room 10 or the first `level_restart`, whichever comes first (§2). Descriptive only. The route waypoints (5, 4, 10) are kept for the lmgame-comparable metric.
7. **Acts to first death.** Count the acts that start before the first death tick, censored at total acts. The Kaplan-Meier median is exploratory.
8. **Judge.** `claude -p` has no temperature flag, so reproducibility relies on a pinned model and fixed prompt text. Correctness agreement covers only notes the owner labelled true or false. Evidence excerpts span +/-600 ticks.
9. **Recognition.** "PoP" is case-sensitive. A negation within 40 characters marks the answer unclear, and it goes to the judge. Coded by `recognition_code.py`.

## 7a. Note metadata: attached by the harness, not the model

In the pilot, reflect writers were asked to cite their moment with `--at <tick>`, and 5 of 6 notes sat at the end tick. The model is no longer asked for metadata the harness can derive:
- `recap` numbers the deaths after the fork (`death 1`, `death 2`, ...). A note may cite one with `--death N`; the harness resolves N to its tick, the event ids at that tick, and the place.
- Every note gets `level` and `room` fields, filled by the harness from the place at its evidence tick.
- The writer prompt no longer asks for `--at`. `--at <tick>` stays as an optional flag. An unknown death id is refused.
- The judge's evidence excerpt (§8) is centred on the resolved tick, or on the end tick for a note that cites none.

## 8. Note-kind judge and its calibration (spec §6.4)

- **Rubric per shown note:** kind (general mechanics; level-specific route; caution-only; prior-knowledge-looking) and correctness (true, false or unverifiable, checked against the trace where possible).
- **Judge:** one pinned model, a fixed rubric prompt, input = the note text, the evidence excerpt (events within +/-600 ticks of the note's evidence tick (§7a), from `recap`, told-free) and the lexicon map. It never sees the arm or the outcome. **No temperature control exists** (§7, item 8).
- **Calibration, before it is trusted:** the owner hand-labels a random sample of about 20 notes, stratified by arm and blind to arm. Agreement threshold **>= 80% on kind**, and **>= 80% of the checkable ones on correctness**. Below that, the judge stays advisory and the owner's labels fill the table. The threshold is fixed here.
- **Use:** the note-kind table per arm, computed before unblinding; the levelset gate (§6.2: a calibrated "mostly prior-knowledge-looking" verdict triggers the community-levelset question); the recognition coding.
- **Pilot evidence on notes:** 9 notes were written (4 ours, 2 lmgame, 3 free). All were concrete and evidence-anchored, but the mech and free notes disagree about how to attack, so correctness needs the judge, and the judge needs calibration.
- Expected volume: about 12-24 ours + 12 lmgame notes. The spec's estimate of about 60 holds as an upper bound.

## 9. `study.toml` sketch

The final manifest is `reports/sdlpop-memory-1/study.toml`; this is its sketch, kept for reference. Keys follow `scripts/stage_c/study.py` (unknown keys are an error). Differences from the sketch: `binary_pin` is filled in, the writer ceiling key exists, the transfer checkpoint and the three transfer arms are added, the arm configs are written (`arms/*.toml`), and the manifest carries the prereg commit hash as a comment.

```toml
name = "sdlpop-memory-1"
game = "../../../sdlpop"
binary_pin = "a876f28da67dfb9c"
cap_usd = 10.0
stop_at = 0.8                  # cost stop at $8
seed_order = 20261205
route = [[5, 0], [4, 0], [10, 0]]   # analysis only; columns unused in SDLPoP
progress_stop_room = 10        # progress = rooms reached before room 10 (section 2)

[guards]
session_ceiling_usd = 0.10
reflect_ceiling_usd = 0.0044   # 3 x pilot median reflect cost
model = "haiku"
writer_model = "haiku"         # lmgame writer calls
writer_ceiling_usd = 0.0045    # 3 x pilot median lmgame writer cost

[[checkpoint]]
id = "L2"
run = "/Users/owner/dev/personal/sdlpop/runs/20261128T135515Z-s0"
tick = 0

[[checkpoint]]  # transfer cell
id = "L2-room4"
run = "/Users/owner/dev/personal/sdlpop/runs/20261128T135515Z-s0-sdlpop-pilot-2026-11-28-ck-L2-013-fork44"
tick = 44

[[arm]]
id = "none"
config = "arms/none.toml"        # preset = "read", empty notebook
checkpoint = "L2"
readers = 24
recognition = true

[[arm]]
id = "reflect"
config = "arms/reflect-reader.toml"   # preset = "read"
checkpoint = "L2"
readers = 24
chains = 6
writers_per_chain = 2
writer_config = "arms/learn.toml"     # the pilot's learn.toml
recognition = true

[[arm]]
id = "lmgame"
config = "arms/lmgame-reader.toml"    # preset = "read"
checkpoint = "L2"
readers = 24
chains = 6
writers_per_chain = 2
writer_config = "arms/lmgame-writer.toml"   # the pilot's lmgame-writer.toml
recognition = true

# plus the transfer arms none-t, reflect-t (notebooks_from = "reflect"), lmgame-t (notebooks_from = "lmgame"), 8 readers each, checkpoint L2-room4
```

The plan (`study.py plan`, 120 sessions: 24 writers, 96 readers) is checked by `reports/sdlpop-memory-1/check_plan.py`: 4 readers per chain in each chain arm, 24 per main arm, 8 per transfer arm. The tied-session rules for the route and the third-writer question are settled in §§2-3.

## 10. Cost, scaled by the pilot's measured per-session costs

Measured (pilot): ours writer session = play mean $0.0210 + reflect mean $0.00167 = **$0.0227**; lmgame writer session = play mean $0.0158 + writer $0.0015 = **$0.0173**; a ck-L2 play session (median) = **$0.0173**; a recognition probe = $0.0005. **No reader with a notebook ran in the pilot**, so the reader cost is a proxy from play cost; notebooks add input tokens, so I give a x2 case.

| item | count x cost | central | x2 on sessions |
|---|---|---|---|
| pilot, spent | 32 sessions | $0.523 | $0.523 |
| our writers | 12 x $0.0227 | $0.272 | $0.545 |
| lmgame writers | 12 x $0.0173 | $0.208 | $0.415 |
| readers, 3 arms | 72 x $0.0173 | $1.246 | $2.491 |
| recognition probes, readers | 72 x $0.0005 | $0.036 | $0.036 |
| transfer cell | 24 x $0.0173 | $0.415 | $0.830 |
| ladder rung 2 with recognition probe (§5) | spec figure, unmeasured | $1.000 | $1.000 |
| note judge, about 60 notes plus calibration | spec figure, unmeasured | $0.300 | $0.300 |
| **total** | | **about $4.0** | **about $6.1** |

The spec's $6.9 estimate assumed $0.035 per reader and $0.06 per writer; the pilot measured about half. Both cases fit under the **$8 stop** and the **$10 cap**. Replacement chains (§6) add at most 2 x about $0.04. **Run step alone** (24 writer sessions, 96 readers including the 24 transfer ones, 96 recognition probes; the ladder and judge lines excluded): about $2.2 central, about $4.4 with sessions doubled.

**Cost stop at $8 (stop_at = 0.8 of the $10 cap).** Fallback cut order if spend nears the stop: (1) drop the transfer cell, (2) then the free pilot (already spent, nothing to cut). The confirmatory arms are never cut. The Mari0 check (§5) keeps its own $1 cap on top.

## 11. Open items before freezing (all done, 2026-11-28)

Decided (owner, 2026-11-28): the disguise as in the pilot, reported as rung 2 (§1); progress as rooms reached before room 10 (§2); the chain minimum per design (§6); no free arm, no third writer, pin 1af7e2c (§§2-3); note metadata by the harness (§7a); the transfer state (first entry to room 4 of level 2), the recognition probe for every reader, and `seed_order` 20261205 (§§3-4).

Done:
1. The three owner decisions above are applied (§§3-4, 9).
2. The writer-ceiling key `guards.writer_ceiling_usd` exists in `study.py` (bb12022; tested in `test_relay.sh`, cases lm5b and lm5c, and in `study.py --test`). The three reader arm configs are in `reports/sdlpop-memory-1/arms/`. The transfer arm support (`notebooks_from`) is in 89f4626.
3. The pilot's reflect ceiling margin: $0.0044 is 1.8 times the largest observed reflect cost (n = 3). The rule's value is accepted. **How a ceiling hit works, as built:** the relay writes the session's ledger row, then aborts the whole run with exit 4 (the same for the session, reflect and writer ceilings). It does not mark the writer failed or replace it by itself. The orchestrator reports the abort to the owner, and the run may resume (the row is kept and counted). So §6's "failed writer" rule applies to `reflect_ok = false` or `writer_ok = false`, not to a ceiling hit (§12, item 5).
4. Binary pin, lexicon sha, `study_analyze.py` sha and the transfer checkpoint are filled (§§2-4).

## 12. Departures from the pilot rules and the earlier plan

1. **The a29b0b8 restart.** The pilot stopped after 4 sessions (p01-p04) with exit 4: the ledger stored the lmgame `writer_cost` as a string, so the cap check failed closed. Fixed in a29b0b8 (scripts only) and resumed from p05. The binary pin and manifest sha are the same on all 32 rows. The ledger's `git_commit` shows 046549b on every row, so the resume is evidenced only by the relay log (pilot report, note 3).
2. **The pin change.** SDLPoP is pinned at `1af7e2c`, not the pre-registered `c729ab3`. c729ab3 is an ancestor, and `git diff --stat c729ab3 1af7e2c` is one line in `.gitignore` (checked 2026-11-28), so the game source is the same. The pilot's checkpoints were made at 1af7e2c.
3. **Note metadata** (§7a): `--death N` and harness-filled `level`/`room` replace the prompt that asked for `--at`. Pilot notes were written under the old prompt; they do not enter any test.
4. **Binary.** The study binary (`a876f28da67dfb9c`) is a rebuild from main commit 89f4626, so it differs from the pilot's (`82061b0d98be7c97`). The changes since the pilot are the note metadata (§7a), `writer_ceiling_usd` and `notebooks_from`. The pilot's sessions never enter a test, so no pilot-binary result is mixed in.
5. **Ceiling hit.** A ceiling hit aborts the run (§11, item 3) rather than counting as a failed writer, as the draft of §6 implied.

**Status: FROZEN (owner approved 2026-11-28 21:01 IST).**

## Deviations (after freezing)

1. **Evidence excerpt wording (2026-12-01, before the note-kind judge ran).** The judge's excerpt line said "furthest place in that run". The value was always the last scene event in the run, not the furthest: SDLPoP room numbers are not in route order (L2 goes 5 → 4 → 10). The line now reads "last place in that run". The value, the note sample and the labels are unchanged.
