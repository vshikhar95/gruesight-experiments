> **Note (2026-12-01):** this is a design record the base-layer build started from. Names such as `study.py`, `--study`, `plan.jsonl`, `ledger.jsonl` and `act` are historical.
> What was built is described in `docs/base-layer-design.md` section 12, and how to use it is in `docs/experiment-howto.md`.

# Experiment gates: a plan can't claim what the code doesn't do (spec, draft 5, 2026-11-29; owner decisions in §12)

**Draft 5 (2026-11-29):** applies the changes `docs/run-data-model.md` §9a asked for (the seal, `snapshot`, `rejected.jsonl`, legacy reader: §3, §8, §9); vocabulary follows `GLOSSARY.md`; no design decision changed.

**Status:** design only. Nothing here is built. Implementation waits until the running confirmatory experiment (`sdlpop-memory-1`) has finished, because `relay.sh` re-reads `study.py` on every resume (§9).

## 1. Why

The design spec said readers run "in a fixed interleaved order", and that "the interleaved order keeps the arms balanced at any stop" (`docs/run-settings-and-memory-0.md` §6.3). `study.py` does a seeded shuffle, which is balanced only in total: in the frozen plan, reader runs 1-54 of 72 are reflect 22, none 17, lmgame 15. A person reading `check_plan.py` output found the gap, and found it by luck. Nothing failed.

Two more slips of the same kind:
- The pilot's ledger stored the lmgame `writer_cost` as a string, so the cap check failed after 4 runs (prereg §12.1). An end-to-end run through relay, ledger check and analysis on the mock game would have caught it before any money was spent.
- The prereg's "FROZEN" status and its recorded shas are honour-system: nothing compares them with the files at run time.

**Goal:** a written claim about how an experiment runs is a test; the test runs against the real plan and code; the tools refuse to run, or to report, when a test fails. Claude, Codex and the owner get the same refusals, because the refusals live in the tools.

## 2. Terms

Shared vocabulary (experiment, arm, planned run, run, chain, notebook, step, episode) is in `GLOSSARY.md`. In code names, `study` means an experiment: `study.py`, `studydir` (an experiment's directory), `relay.sh --study`, `reports/<study>/`. Here an experiment is one `relay.sh --study` manifest and everything it produces; pilots are experiments. A **reader run** and a **writer run** are runs whose planned run has that role. Spec-local terms:

- **Pre-registration (prereg):** the plan, written and frozen before any run starts.
- **Claim:** one statement in the prereg about what the plan, code or data handling does (counts, order, seeds, exclusions, tests). Claims about the world ("notes help") are hypotheses, not claims.
- **Check:** a Python function that passes only if a claim is true of the real plan, code or ledger.
- **Gate:** a point where a tool refuses to go on unless the checks pass.
- **Freeze record:** `reports/<study>/freeze.json`, written by the freeze tool and committed. It records what the checks passed against.
- **Ledger:** `ledger.jsonl` in the experiment dir (under the game's runs dir, outside the repo), one row per run, written by the relay. Once the experiment record is in the database (`docs/run-data-model.md` §5), the rows live in its `attempts` table and `ledger.jsonl` only exists for legacy experiments.
- **Ledger check:** the comparison of the ledger with the plan (`study.py verify`).
- **Dress rehearsal:** the real plan and the real analysis, run many times on simulated players with a known true effect.
- **Weak null:** no average effect, but chains differ from each other. The **sharp null** is no effect for anyone.
- **MIDA:** a way to write a design in four parts: Model, Inquiry, Data strategy, Answer strategy (from DeclareDesign; §4).
- **Balanced order:** reader runs are ordered so that at every stop, each arm and each chain has within one reader run of its planned share (§6).

## 3. The pieces

| piece | where | what it does | gate |
|---|---|---|---|
| claim tags | the prereg | each claim carries an id, `{C:order-balanced}` | |
| per-experiment checks | `reports/<study>/prereg_checks.py` | one function per claim id | |
| freeze | `study.py freeze MANIFEST` | every claim has a check, every check passes, the rehearsal passes; writes `freeze.json` | **G1** |
| start gate | `relay.sh --study` calls `study.py gate` | refuses to start or resume unless `freeze.json` matches the current files and the quick checks pass | **G2**, exit 6 |
| ledger check | `study.py verify MANIFEST` | the ledger against the plan; the relay runs it at every exit that isn't a crash | **G3**, exit 7 |
| analysis gate | inside `study_analyze.analyse()` | runs `verify` first, raises on failure | **G4** |
| dress rehearsal | `study_rehearse.py MANIFEST` | the diagnosis table (§7); freeze requires it | part of G1 |
| plumbing test | one more `--study` case in `test_relay.sh` | relay → verify → analysis on the mock game | part of G1 |
| commit hook | `.githooks/pre-commit` | quick checks when experiment code changes | **G5** |

New files: `freeze.json` per experiment, `prereg_checks.py` per experiment, `study_rehearse.py` once, the hook. The experiment scripts stay stdlib Python, like `study.py`. The claim checks run under **pytest**, a declared dependency of the gates (owner, 2026-11-28 22:39 IST).

**Considered and not used:** requirements-traceability plugins, Concordion/Gauge (spec-by-example runners), the pre-commit framework, jsonschema/pandera for the ledger, DVC for pinning. None of them knows our planner or analysis, which every check has to call, and pytest markers already link a check to its claim.

**Gates fail closed.** A gate passes only when every command it runs exits 0. Any other exit blocks: a failing check, a crash, a missing pytest, and pytest's exit 5 (no tests collected) all block alike. No exit code is special-cased, so a missing package or an empty check file can't turn into a pass. One test covers this: a failing check blocks the runner. Because the gate treats every non-zero exit the same way, that test also covers a missing pytest, which needs no test of its own.

**One reader of the experiment record.** Every gate (verify, G3, G4, G5, the rehearsal) reads ledger rows through one function, `rows(studydir)` in `study.py`. Today `rows` reads `ledger.jsonl`. When the experiment record moves into the per-workspace SQLite database (`docs/run-data-model.md`), `rows(studydir)` is `snapshot(studydir)[0]`: `snapshot` returns `(rows, records_sha256)` from one read, so G4 can cite the sha of the rows it analysed (data model §5.1). A legacy experiment, one that ran on `ledger.jsonl`, is read only by `rows(studydir, legacy=True)`, which is the only code that reads `ledger.jsonl`; `verify --legacy` uses it (§9).

## 4. The prereg template (MIDA)

A new prereg, pilot plans included, has these sections. The current prereg maps onto them, so nothing in it is lost.

- **M, Model.** What we think produces the data: base deaths per act (from the pilot), how much chains differ (chain SD), act-count spread, zero-act, INVALID and writer-failure rates. The numbers live once, in the manifest's `[rehearsal]` table (§7), and the prereg quotes them; nobody retypes them.
- **I, Inquiry.** The quantity we want, e.g. Cliff's delta of deaths per act, reflect vs none, at this checkpoint.
- **D, Data strategy.** Arms, counts, chains, checkpoints, order, seeds, ceilings, stop rule, exclusions.
- **A, Answer strategy.** Tests, corrections, the positive and clear-null rules, sensitivity analyses.
- **Diagnosis.** The rehearsal's table (§7), pasted by the tool, never typed. The power figure the prereg quotes comes from here.
- **Departures.** As §12 today: one line per re-freeze.

**Rule for D and A:** they are written as bullets and table rows only. Every bullet or row carries a claim tag `{C:<id>}`, or `{C:manual: <who> <when>: <reason>}` for something code can't check (e.g. `{C:manual: owner, before unblinding: labels 20 notes}`). The freeze refuses untagged bullets or rows in D and A. Why not simply check whatever tags exist: the claim that drifted was an untagged sentence, and the owner's rule is that a claim without a check fails the freeze. Forcing D and A into tagged items is the only way a tool can see every claim. It also does not make weak checks impossible; §11 says what covers that.

## 5. Claims, checks, freeze

`prereg_checks.py` is a pytest file. Each test carries its claim id and phase as markers, `@pytest.mark.claim("order-balanced")` plus `@pytest.mark.pre` or `@pytest.mark.post`, and takes a `ctx` fixture from the experiment's `conftest.py`, which `study.py` provides:

- `pre` tests run at freeze (G1), at every start (G2) and in the commit hook (G5). `ctx` holds the manifest as `study.load` returns it, the plan rows from the real `study.build`, and the real `study` and `study_analyze` modules.
- `post` tests run in the ledger check (G3, G4). `ctx` adds the ledger rows (from `rows(studydir)`) and the run dirs.

The gates run `pytest -m pre` or `pytest -m post` on the file. The freeze gets the claim ids from `pytest --collect-only` and compares them with the prereg's tags.

The two phases are separate because G2 and G5 must run before any data exists. A claim may have both. A claim with no test, or a test with no claim marker, fails the freeze.

Example, the claim that went wrong:

```python
# D: "Reader runs are ordered so that at every stop each arm, and each chain within an arm, is within one reader run of its share. {C:order-balanced}"
@pytest.mark.claim("order-balanced")
@pytest.mark.pre
def test_order_balanced(ctx):
    readers = [r for r in ctx.plan if r["role"] == "reader"]
    want = collections.Counter(r["arm"] for r in readers)
    seen, chains = collections.Counter(), collections.defaultdict(collections.Counter)
    for k, r in enumerate(readers, 1):
        seen[r["arm"]] += 1
        if r["chain"]:
            chains[r["arm"]][r["chain"]] += 1
        for arm, n in want.items():
            assert abs(seen[arm] - k * n / len(readers)) <= 1, (k, arm, dict(seen))
        for arm, c in chains.items():
            assert max(c.values()) - min(c.get(i, 0) for i in ctx.chain_ids(arm)) <= 1, (k, arm, dict(c))
```

Written first, against today's shuffle, this fails at reader run 9 of the frozen plan: two lmgame-t reader runs have run when 0.75 are due. That is the TDD step. It passes once `study.py` builds the balanced order (§6).

**What a check must not do:** compute the claimed behaviour with its own copy of the logic. Checks call the real functions and inspect the real plan, ledger or analysis output. A check that re-implements the shuffle to test the shuffle is the spec/code gap again. Code can't enforce this, so the expert review of each `prereg_checks.py` looks for it (§11).

**Generic checks in `study.py`, for every experiment:** each arm's planned reader runs, chains and writer runs are in the plan; the plan is deterministic (two builds give the same bytes); and the ledger checks in §8.

**Freeze** (`study.py freeze MANIFEST`, G1) refuses unless:
- every D and A item is tagged, every tag has a check and every check a tag;
- every `pre` test passes;
- the rehearsal (§7) and the `test_relay.sh` plumbing case pass on the current files;
- every file in the pin set below is committed and unmodified.

It writes `freeze.json`:

```json
{"study": "...", "prereg": "docs/...md", "git_commit": "...", "python": "3.12.x",
 "plan_sha256": "...", "manifest_sha256": "...",
 "pins": {"<path>": "<sha256>", "...": "..."},
 "launcher_sha256": "...", "reflect_sha256": "...", "writer_sha256": "...", "binary_pin": "...", "lexicon_sha256": "...",
 "claims": {"order-balanced": ["pre"], "...": ["pre", "post"]}, "manual": ["owner, before unblinding: labels 20 notes"],
 "rehearsal": {"inputs_sha256": "...", "table": {"...": "..."}, "passed": true}, "departures": []}
```

**The pin set is computed, not typed:** `relay.sh`, every Python file under `scripts/stage_c/` that `study.py`, `study_analyze.py` or `relay_lib.py` imports (found by walking their imports), the prereg, the manifest, the arm configs and `prereg_checks.py`. The relay already hashes the launcher (`run-child.sh` plus `players/claude/.claude/settings.json`), the reflect and writer prompts and the binary. Freeze records those same values, and the relay compares its own with them at start.

The owner's approval stays a human step. The freeze tool makes a freeze possible, the owner's OK makes it happen, and the commit that adds `freeze.json` is the frozen point.

**Departures.** If any pinned file must change after freeze (the pilot's a29b0b8 fix is the model case), G2 refuses until `study.py freeze --departure "<one line>"` re-runs every check, the rehearsal and the plumbing test on the new files, then appends the line and the new shas to `departures`. The prereg's Departures section gets the same line. A mid-run fix is allowed, but never silently. Pins are whole-file shas, so a comment edit also needs a re-freeze. Hashing only the plan would miss the case that actually happened: a relay bug that left the plan unchanged.

## 6. Balanced order of reader runs (the new default)

`study.py` gets a manifest key `order = "balanced" | "shuffled"`.

- **Arms, by largest deficit:** for reader run k, the arm whose planned share most exceeds what it has had so far (k × share − seen) goes next. Ties are broken by a `seed_order` draw. This keeps every arm within one reader run of its share at every stop, for any counts (24 and 7 included), with no block size to choose (checked by simulation over 3,000 random count sets: worst deviation exactly 1.0).
- **Chains, by appearance:** within an arm, reader runs take chains in the order they appear, cycling through a list of the chain ids that is re-permuted by `seed_order` on each pass. So each arm's chain counts differ by at most 1 at every stop, and chains are not tied to the early or late part of the run. Arms with `notebooks_from` (reflect-t: 8 reader runs on 6 chains) work the same way. Today's code assigns chains by the reader's index before the shuffle, which is why the order and the chains drift apart.
- **Default:** manifests written from the template have `order = "balanced"`, and the freeze refuses a manifest with no `order` key. A manifest without the key still plans as `shuffled`, so the frozen sdlpop-memory-1 plan rebuilds byte for byte (§9).
- **The test does not change.** `perm_p` permutes reader runs freely. That stays valid under balanced order. The order exists so that a stop leaves the arms comparable and time drift lands evenly, not to change the analysis.

## 7. Dress rehearsal

`scripts/stage_c/study_rehearse.py MANIFEST` runs the diagnosis. The end-to-end plumbing is a separate `--study` case in `test_relay.sh`: mock game, the existing stub child (moved to its own file, `scripts/stage_c/stub_child.sh`, so both use it), a fixture freeze made by `study.py freeze` in the test's temp dir, and then the real `verify` and `analyse`. That case is what would have caught the `writer_cost` string.

**Model and settings.** The manifest's `[rehearsal]` table holds the model: base rate, effect sizes to try, chain SD, act-count spread, zero-act, INVALID, leak and writer-failure rates, and deaths overdispersion (negative binomial). The relay ignores the table. Sims, seeds and the pass thresholds live in `study_rehearse.py`, not the manifest, so tuning the model can't move the bar.

**Worlds:**
- **sharp null:** no effect, no chain differences;
- **weak null:** no average effect, chains differ by the chain SD. Only notebook arms have chains, so `none` varies less than the others, and a reader-level permutation test can reject too often. This world exposes that;
- **effect:** the smallest effect of interest (delta −0.4) with the same chain SD, plus any other sizes the prereg names.

**Per simulation:** take the real plan rows, draw an outcome per row, write runs in the trace format `study_analyze.py` reads, then run the real `verify` and `analyse` at the full plan, at 50%, and at a random stop anywhere in the plan, including during the writer phase, where the required output is "incomplete, no test". Each simulation uses its own seed. The rehearsal uses 2,000 permutation reps (the real analysis uses 100,000; same code path). The delta CI is computed on a 200-sim subsample, because it is slow (4,000 reps per bisection step).

**Table** (sims: 1,000 per null world, 400 per effect size):

| | 50% | random stop | 100% |
|---|---|---|---|
| arm and chain count spread (max − min) | | | |
| raw p < 0.05, reflect vs none: sharp / weak null | | | |
| Holm family error: sharp / weak null | | | |
| P(positive): each null world / effect (power) | | | |
| P(clear null): effect world / sharp null | | | |
| CI coverage of the true delta; share of CIs with no end | | | |

The "true delta" comes from 10⁶ simulated pairs. Coverage tests the code, not the CI's pure-shift assumption.

**Pass rule (part of G1), at 100%:**
- raw-p false-positive rate in [0.03, 0.07] in both null worlds (at 1,000 sims the Monte-Carlo error is about 0.007; a low rate is a broken test too);
- Holm family error ≤ 0.065;
- P(clear null | delta −0.4) ≤ 0.07, the error the "clear null" label must avoid.

Power is reported, not gated: whether 0.67 is enough is a decision, not a bug. The prereg's power figure is the rehearsal's number.

**Mutation canaries.** The rehearsal also runs a few known-broken analyses (sign flipped, Holm off, chain rule off, leak rows kept) and must show that the pass rule or the positive rule changes for each one. A pass rule that has never failed proves nothing.

**No Python port of DeclareDesign was found** (searched 2026-11-28). Closed-form power tools (e.g. `statsmodels`) can't drive our planner or permutation analysis. A second copy of the design in R would be exactly the second copy that drifts.

## 8. Ledger check and the run gates

**Ledger check** (`study.py verify MANIFEST`). It rebuilds the plan with `study.build` (never reading `plan.jsonl`, which every relay start rewrites) and compares its sha with `freeze.json`'s `plan_sha256`. It fails on:
- a field of the wrong type (a dict of expected types per field; the `writer_cost` string). Once the record is in the database, its JSON-type checks on the four costs back this up (`docs/run-data-model.md` §5); the dict stays, since it covers every field;
- an original row (idx ≤ the plan's count) whose `arm`, `role`, `chain`, `seq`, `config_sha256` or `nb_src` differs from its plan row, or a plan idx with two original rows;
- a replacement writer run (idx above the plan count) without a `replaces` that names an existing failed writer run of the same arm, chain, seq and try; more than one replacement per planned run;
- try-2 writer runs (`chain_try = 2`) for a chain whose try-1 notebook had 2 or more notes;
- more than one `manifest_sha256`, binary sha or `launcher_sha256`, or a model other than `guards.model` / `guards.writer_model`;
- a row whose `freeze_sha` (a new field: the sha of the freeze record when the row ran) is neither the freeze nor one of its departures;
- a leak row not marked INVALID, or exclusion counts (INVALID, leak, zero-act) that differ from what `analyse` drops;
- any `post` test failing;
- a non-empty `<studydir>/rejected.jsonl`: a row the database refused at insert (`docs/run-data-model.md` §5);
- for a sealed experiment, a `records_sha256` recomputed from the database that differs from the seal (`docs/run-data-model.md` §5.1).

*Changed by the base-layer build (2026-12-01; see `docs/base-layer-design.md` section 12; the code is the authority).* A writer run is replaceable when it failed (its status is not `ok`, or its `note_ok` is false) by a row of the same arm, chain, seq and try, or, for a chain whose try-1 writers wrote fewer than 2 notes, when it is a first-try row and the replacement is a try-2 row at the same seq (an `ok` first-try row can be replaced this way). A row a valid replacement names has the exclusion reason `replaced`, always applied like `invalid`: it is not in the kept counts or the analysis, and its ending and budget findings are flags. A row's `model` is what the player's result says ran (several models are joined by commas), for every role; on an `ok` row each must contain `guards.model`; `guards.writer_model` guards the note method's own calls (`note_model`, `note_cost`). `transport` and `step_grain` must be the same across every row that has a run (an excluded or replaced row too); `surface_sha256` and `prompt_sha256` (the hash of the exact prompt the player was sent) are checked per arm and role over the kept rows. Every row of a `plumbing = true` manifest carries `plumbing: true`. The plumbing record is made by `scripts/stage_c/plumbing_run.sh MANIFEST`, which derives the twin of any real manifest and runs it through the real relay (`docs/experiment-howto.md` section 6).

Missing plan rows are not a failure. The check reports **complete**, **stopped at the cost cap** (ledger total ≥ cap × stop_at, from the ledger, not the log; the total includes the costs in `rejected.jsonl`, so spend is never undercounted) or **incomplete**, with arm and chain counts after exclusions. A killed run writes no row (rows are written at the end of a run), so a kill shows up as incomplete.

**The gates in the tools:**
- **G2, start.** `relay.sh --study` calls `study.py gate` before its first run and on every resume: freeze record committed and unchanged (`git show <freeze commit>:<path>` equals the file), the pins match, the `pre` tests pass. On the first run the relay copies `freeze.json` into the experiment dir, beside `bin/`, and every later start refuses a difference. Refusal is exit 6.
- **G3, at exit.** A single `finish` function in the relay, called before every cap `exit 0` and at the normal end, runs `verify` and writes `<study dir>/status.json` (reason: done or cap; ledger rows; verify result). When `verify` passes and reports **complete** or **stopped at the cost cap**, `finish` also seals the experiment: it records `records_sha256` from `snapshot` in a seal row, after which the database refuses edits to that experiment (`docs/run-data-model.md` §5.1). An **incomplete** experiment is not sealed, so it can resume. To resume a sealed experiment (a raised cap) or apply a departure after the seal, `study.py unseal STUDYDIR --reason "<line>"` deletes the seal and appends the reason to `status.json`; the next `finish` seals again with a new sha. A failure turns exit 0 into exit 7. Crash paths (`die`, exits 2-5) don't call it, so they keep their own code. The relay's header comment and `test_relay.sh`'s exit-code cases change with it.
- **G4, analysis.** `analyse()` itself runs `verify` and raises on a failure, so neither `__main__` nor an import of `study_analyze` can skip it. `analyse()` refuses an unsealed experiment, except a legacy one. The report header carries `records_sha256` from the same `snapshot` call that supplied the rows it analysed, and the verify result; a legacy experiment cites `ledger_sha256`, the sha of `ledger.jsonl`, instead, so a report can't cite the wrong kind (`docs/run-data-model.md` §5.1).
- **G5, commit.** `.githooks/pre-commit` runs when a staged file is under `scripts/stage_c/` or `reports/`. It runs `study.py --test`, `study_analyze.py --test`, and the `pre` tests of every experiment whose `freeze.json` is in the repo and whose experiment dir has no `status.json` saying done (a missing experiment dir means "not running here", which passes). Budget: a few seconds. Anything slower moves to freeze. The hook is installed once per clone (`git config core.hooksPath .githooks`).

**Who this catches.** Claude, Codex and the owner all start runs through `relay.sh` and analysis through `study_analyze.py`, so G2-G4 apply to all of them, with no bypass flag. G5 can be skipped with `git commit --no-verify` or by never installing it. That is acceptable, because G2 runs the same checks before the next run. G5 only gives the warning earlier. Agent hooks are not used.

**What stays open.** Someone can edit the gate code itself. That is a pinned file, so it needs a re-freeze with a departure line, which the history then shows.

**Scope.** Every `relay.sh --study` run, pilots included: a pilot plan is a short MIDA prereg with its own claims and freeze. Ad hoc runs (a direct `gruesight` run, `relay.sh` without `--study`) are not gated, and their data can't be cited as an experiment result.

## 9. Rollout, after sdlpop-memory-1 finishes

Smallest first, each step test-first in `study.py --test` / `test_relay.sh`:
1. `verify` with a `--legacy` mode (no freeze record, so no freeze or pin checks; all plan and ledger checks; output marked legacy). Run it on sdlpop-memory-1's ledger before its analysis is trusted. It reads the ledger through `rows(studydir, legacy=True)`.
   Also in this step: `study_analyze.py`'s writers' curve and notes-per-writer include try-1 writer run rows of replaced chains; they must use the final try only (found in review).
2. G3 (`finish`, `status.json`) and G4. The seal, `study.py unseal`, `records_sha256` and `snapshot` arrive with stage 1 of `docs/run-data-model.md`, which lands after steps 1-2. Until then `rows` reads `ledger.jsonl`, nothing is sealed, G4 cites `ledger_sha256` and does not require a seal.
3. Balanced order.
4. Claim tags, checks, freeze, G2.
5. Rehearsal, the plumbing case, the stub moved out of `test_relay.sh`.
6. G5 and the template.

Until then, no edit to `study.py`, `relay.sh`, `relay_lib.py` or `study_analyze.py` reaches the main checkout.

## 10. Where MLflow would take over

Not now. The owner expects to need run comparison, search across experiments and fine-tuning runs. That is what a tracker is for, and MLflow (version 3.7 or later, where SQLite is the default backend) runs locally. When the need comes:
- an experiment becomes an MLflow experiment and a ledger row a run, with its scalar fields as params and metrics. `freeze.json`, `status.json` and the rehearsal table become artifacts, which MLflow keeps in a local artifact directory beside the SQLite file, not in the database. Long or nested fields go to artifacts too;
- a small exporter reads the ledger only after G3 passes, so MLflow only ever holds checked data;
- the gates, claim checks, balanced order, plan and rehearsal stay in gruesight. They are about this rig's plans and code, which no tracker knows about.

Nothing in this spec should grow into run storage, dashboards or search.

## 11. Limits

- A claim can carry a weak check. The freeze proves coverage, not quality, so each `prereg_checks.py` is reviewed (the `expert-review` skill) with its prereg.
- `{C:manual}` is an escape hatch. Each one must name who verifies it and when. The freeze prints the list, and the owner approves it with the freeze.
- The rehearsal is only as good as its model, and with a 6-run pilot the model is rough. It tests the tools and the analysis under a known truth, not the world. Stop-point rates assume the stop doesn't depend on the outcomes (the cost stop mostly doesn't; the prereg's "no interim peeks" rule covers the rest).

## 12. Decisions (owner, 2026-11-28 21:50 IST: "Yes for all.")

1. **A code change during a run:** G2 refuses until a re-freeze with a departure line (§5), even for a comment edit.
2. **sdlpop-memory-1:** after it finishes, `verify --legacy` runs on its ledger before the analysis is trusted, plus a post-hoc `prereg_checks.py` for its §§3-6 claims, reported as an audit, not a gate.
3. **The weak null in sdlpop-memory-1:** once the rehearsal exists, its weak-null world runs on the frozen design, and the measured false-positive rate is reported beside the result as a known limitation. The frozen test is unchanged.
4. **Rehearsal pass rule:** as in §7 (raw false positives in [0.03, 0.07], Holm <= 0.065, wrong clear null <= 0.07); power reported, not gated.

The writers'-curve fix is rollout step 1 (§9).
