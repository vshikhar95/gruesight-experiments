"""The shape of an experiment's `prereg_checks.py` (gates section 5) and the hooks the dress rehearsal needs of it (gates section 7).
Copy this file beside the manifest as `prereg_checks.py` and replace the bodies. Nothing here runs: the file is pinned like the rest of stage_c.

Checks (pytest, run by the gates in a subprocess): each test carries `@pytest.mark.claim("<id>")` and `@pytest.mark.pre` and/or `@pytest.mark.post`
and takes the `ctx` fixture (manifest, plan, real modules; `ctx.rows` for post). See gates section 5.

Rehearsal hooks (module-level functions, imported in-process by exp_rehearsal; both are REQUIRED, the freeze refuses without them):

    rehearsal_decide(rows, manifest, rng)
        rows      the whole simulated ledger, a list of ledger-row dicts (every plan row; exclusions are yours to apply, e.g. exp_verify.excluded(row, manifest, replaced): `replaced` is the set of idx that another row's `replaces` names, as `exp_verify.replaced_idx` computes it from the plan);
                  or a PREFIX of it, in plan order, when the rehearsal tests a stop at 50% or at a random point
        manifest  the validated manifest dict
        rng       a random.Random seeded from the manifest seed, the world, the simulation, the stop and the hook name. Use it, or the global
                  `random` (also seeded per call and restored afterwards), for any resampling: the same manifest gives the same rehearsal.
                  A hook declared with two parameters is called without it.
        returns   {"reject": bool,       the pre-registered test rejects at its own alpha (include any multiplicity correction: this is the
                                          false-positive rate under the nulls)
                   "positive": bool,     the pre-registered positive rule is met (power is its rate under the planned effect; sign flips move it)
                   # optional, each a bool:
                   "clear_null": bool,   the clear-null rule is met (<= 0.07 under the planned effect)
                   "family_reject": bool Holm (family-wise) rejection; REQUIRED when the manifest's [rehearsal] reports lists "holm" (<= 0.065 in the nulls)
                   "ci_covers": bool, "ci_open": bool   the CI covers the true effect / has no end; REQUIRED when reports lists "ci" (reported, not gated)
                  }
                  or {"incomplete": True} when the ledger is incomplete and the analysis refuses to test ("incomplete, no test"). A ledger cut
                  before the last writer run (inside the writer phase) MUST give this; any other prefix may test or not.

    rehearsal_broken = {"<name>": fn(rows, manifest, rng) -> same dict, ...}     AT LEAST ONE
        Known-broken variants of the analysis (gates section 7 names: sign flipped, Holm off, chain rule off, leak rows kept). Each must be caught: the
        variant moves the null reject rate, or the power, by more than three standard errors. Which variants exist depends on the analysis.

The manifest's [rehearsal] table: see exp_rehearsal.py (model: deaths_per_step, chain_sd, overdispersion, step_spread, zero_step_rate, invalid_rate,
leak_rate, note_fail_rate, effect per arm; zero_step_rate applies to readers only, because a real writer run with zero steps blocks `verify` until it is replaced and replacement is not modelled; evidence: base_rate and its sha256; reports = ["holm", "ci"] for the quantities this analysis has).
"""
