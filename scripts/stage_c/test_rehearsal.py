"""The dress rehearsal (gates section 7): rows through the real insert, clustering by plan chain, canaries, the record's content, the freeze's requirements."""
import json, os, re, sqlite3, subprocess, sys
from pathlib import Path

import pytest

import exp_gates, exp_ledger, exp_rehearsal, exp_runstore, experiment
from conftest import CHECKS, CK_ID, make_world, plumbing_counts, plumbing_run, run_id
from exp_db import ExperimentError
from test_gates import fz   # noqa: F401  (the repository-shaped freeze world)

STAGE = Path(__file__).resolve().parent
S = {"sharp_null": 40, "weak_null": 40, "effect": 40}   # simulations for the tests that run the machinery without measuring anything
TEMPLATE_HOOKS = CHECKS[CHECKS.index("def _d(rows)"):]


@pytest.fixture
def rw(new_exp, fake_bin, fast_rehearsal):
    """A rehearsable experiment (the world's manifest and its controlled hooks) and a binary that can `workspace init`; the real workspace is untouched."""
    return new_exp("rw"), fake_bin({})


def with_hooks(exp, text):
    """Replace the hooks in the experiment's checks file with `text` (the claim checks stay)."""
    p = Path(exp.manifest_path).parent / "prereg_checks.py"
    p.write_text(CHECKS[:CHECKS.index("def _d(rows)")] + text)


def real_db_count(workspace):
    c = sqlite3.connect("file:%s?mode=ro" % (workspace / "experiments.db"), uri=True)
    try:
        return c.execute("SELECT (SELECT count(*) FROM experiments) + (SELECT count(*) FROM experiment_runs)").fetchone()[0]
    finally:
        c.close()


def test_rehearsal_rows_pass_the_real_insert(rw, workspace, monkeypatch):
    e, bin = rw
    inserted, real_insert = [], exp_ledger.insert_row
    monkeypatch.setattr(exp_ledger, "insert_row", lambda x, row: (inserted.append((x.id, x.workspace, row)), real_insert(x, row))[1])
    rec = exp_rehearsal.rehearse(e, bin, sims=S)
    assert rec["passed"], rec["problems"]
    assert inserted and all(i.startswith(e.id + "-rehearsal-") for i, _, _ in inserted), "under the experiment's own id plus a suffix"
    assert {Path(ws) for _, ws, _ in inserted}.isdisjoint({workspace}), "never the real workspace"
    assert real_db_count(workspace) == 0 and not (workspace / "experiments").exists()
    assert rec["db"]["rows"] == len([1 for i, _, r in inserted if not i.endswith("-canary")]) and all(n >= 1 for n in rec["db"]["sims"].values())
    assert not [p for p in rec["problems"] if "verify" in p or "post" in p], "well-formed simulated rows pass the real verify and post tests"
    assert {c["name"]: c["caught"] for c in rec["canaries"]}["cost_as_string_refused_by_insert"], "the same insert path refuses what a real row is refused for"


def test_the_inserted_sample_covers_every_row_shape_the_model_makes(rw):
    e, bin = rw
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert rec["db"]["required"] == ["failed_note_writer", "invalid", "leak", "ok_reader", "ok_writer", "zero_step"]
    assert set(rec["db"]["required"]) <= set(rec["db"]["shapes"]) and rec["db"]["not_modelled"] == ["replacement"]
    assert sum(rec["db"]["sims"].values()) >= 3


def test_a_shape_the_model_makes_but_never_inserts_fails_the_rehearsal(rw):
    e, bin = rw
    e.m["rehearsal"]["note_fail_rate"] = 0.999   # an ok writer almost never happens
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert rec["passed"] is False and any("row shape ok_writer was never inserted" in p for p in rec["problems"])


def test_db_sims_below_one_is_refused(rw):
    with pytest.raises(ExperimentError, match="db_sims"):
        exp_rehearsal.rehearse(*rw, sims=S, db_sims=0)


def test_the_post_subprocess_is_pointed_at_the_scratch_workspace(rw, workspace, monkeypatch):
    e, bin = rw
    seen = []
    monkeypatch.setattr(exp_gates, "run_phase", lambda exp, phase, rows=None, collect_out=None, workspace=None: seen.append(workspace))
    exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert seen and all(w is not None and Path(w) != workspace and Path(w).name == "ws" for w in seen)


def test_pytest_subprocess_env_is_scrubbed_and_gets_the_workspace(fz, monkeypatch):
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k no_such_test")
    monkeypatch.setenv("PYTEST_PLUGINS", "no_such_plugin_at_all")
    assert exp_gates.run_phase(fz.exp, "pre") is None, "a narrowing PYTEST_ADDOPTS or a bad PYTEST_PLUGINS must not reach the checks"
    out = []
    monkeypatch.setattr(exp_gates.subprocess, "run", lambda cmd, **kw: out.append(kw["env"]) or subprocess.CompletedProcess(cmd, 0, "", ""))
    exp_gates.run_phase(fz.exp, "pre", workspace="/scratch/ws")
    assert out[0]["GRUESIGHT_WORKSPACE"] == "/scratch/ws" and "PYTEST_ADDOPTS" not in out[0]


def test_scratch_workspace_is_removed_unless_kept_and_when_it_raises(rw, monkeypatch):
    e, bin = rw
    exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert not os.path.exists(exp_rehearsal.last_scratch)
    real = exp_rehearsal.sim_rows

    def boom(exp, plan, base, w, k, flip=False):
        if k == 2:
            raise RuntimeError("part-way")
        return real(exp, plan, base, w, k, flip)
    monkeypatch.setattr(exp_rehearsal, "sim_rows", boom)
    with pytest.raises(RuntimeError):
        exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert not os.path.exists(exp_rehearsal.last_scratch), "removed when the run raises"
    monkeypatch.setattr(exp_rehearsal, "sim_rows", real)
    exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1, keep=True)
    assert os.path.exists(os.path.join(exp_rehearsal.last_scratch, "ws", "experiments.db"))
    import shutil
    shutil.rmtree(exp_rehearsal.last_scratch)


def test_rehearsal_is_byte_for_byte_reproducible_with_a_hook_that_draws_random_numbers(rw):
    """A permutation-style hook uses randomness: the global `random` and the rng it is handed are seeded per call."""
    e, bin = rw
    with_hooks(e, '''import random


def rehearsal_decide(rows, manifest, rng):
    if len(rows) < 5:
        return {"incomplete": True}
    x, y = random.random(), rng.random()
    return {"reject": x < 0.5, "positive": y < 0.5}


def two_args(rows, manifest):
    return {"reject": random.random() < 0.9, "positive": False}


rehearsal_broken = {"two_args": two_args}
''')
    a, b = (exp_ledger.canon(exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)) for _ in range(2))
    assert a == b


def test_rehearsal_clusters_by_plan_chain(tmp_path):
    """Runs in the same planned chain share the chain's draw; chains differ. Large budgets and no overdispersion make the draw dominate the noise."""
    m = make_world(tmp_path)
    t = m.read_text().replace("readers = 2\n[[arm]]", "readers = 16\n[[arm]]", 1).replace("readers = 2\nchains = 1", "readers = 16\nchains = 4")
    t = t.replace("step_budget = 40", "step_budget = 4000").replace("chain_sd = 0.3", "chain_sd = 1.5").replace("overdispersion = 0.2\n", "").replace("zero_step_rate = 0.05", "zero_step_rate = 0")
    t = t.replace("invalid_rate = 0.03", "invalid_rate = 0").replace("leak_rate = 0.02", "leak_rate = 0").replace("deaths_per_step = 0.1", "deaths_per_step = 0.01").replace("{ ref = 0.1 }", "{ ref = 0.6 }")
    m.write_text(t)
    exp = experiment.load(m)
    plan = exp.plan_rows()
    keys = {exp_rehearsal.chain_key(p) for p in plan if p["role"] == "reader" and p["arm"] == "ref"}
    assert keys == {"ref-c%d.jsonl" % c for c in range(1, 5)}, "a reader's chain is its source notebook"
    assert exp_rehearsal.chain_key([p for p in plan if p["arm"] == "none"][0]) is None, "no chain, no cluster"
    u = exp_rehearsal.chain_effects(plan, 1.5, exp_rehearsal._rng(1, "t"))
    assert set(u) == keys and len(set(u.values())) == 4
    base = exp_rehearsal.read_base_rate(exp)
    rows = exp_rehearsal.sim_rows(exp, plan, base, "weak_null", 0)
    by = {}
    for r, p in zip(rows, plan):
        if p["role"] == "reader" and p["arm"] == "ref":
            by.setdefault(p["chain"], []).append(r["deaths"] / r["steps"])
    mean = {c: sum(v) / len(v) for c, v in by.items()}
    within = max(abs(x / mean[c] - 1) for c, v in by.items() for x in v)
    spread = max(mean.values()) / min(mean.values())
    assert within < 0.5 and spread > 2, (within, spread, mean)
    ms = {}
    for r, p in zip(exp_rehearsal.sim_rows(exp, plan, base, "sharp_null", 0), plan):
        if p["role"] == "reader" and p["arm"] == "ref":
            ms.setdefault(p["chain"], []).append(r["deaths"] / r["steps"])
    assert max(sum(v) / len(v) for v in ms.values()) / min(sum(v) / len(v) for v in ms.values()) < 1.5, "the sharp null has no chain differences"


def test_effect_world_changes_only_readers_whose_chain_has_a_note(rw):
    e, _ = rw
    plan, base = e.plan_rows(), exp_rehearsal.read_base_rate(e)
    eff = exp_rehearsal.sim_rows(e, plan, base, "effect", 3)
    flip = exp_rehearsal.sim_rows(e, plan, base, "effect", 3, flip=True)
    assert [r for r, f in zip(eff, flip) if r["arm"] == "none" and r != f] == [], "an arm with no listed effect is unchanged"
    assert exp_ledger.canon(eff) == exp_ledger.canon(exp_rehearsal.sim_rows(e, plan, base, "effect", 3)), "the same seed gives the same rows"


def test_step_spread_applies_only_without_a_step_budget(tmp_path):
    m = make_world(tmp_path)
    m.write_text(m.read_text().replace("step_budget = 40\n", "").replace("step_spread = 0.2", "step_spread = 0.5"))
    exp = experiment.load(m)
    rows = exp_rehearsal.sim_rows(exp, exp.plan_rows(), exp_rehearsal.read_base_rate(exp), "sharp_null", 0)
    assert len({r["steps"] for r in rows if r["steps"]}) > 1 and all(r["steps"] >= 0 for r in rows)


def test_table_cites_its_evidence(tmp_path):
    m = make_world(tmp_path)
    good = m.read_text()
    experiment.load(m)
    (m.parent / "base-rate.json").write_text(json.dumps({"runs": []}))
    with pytest.raises(ExperimentError, match="base_rate_sha256 does not match"):
        experiment.load(m)
    (m.parent / "base-rate.json").unlink()
    with pytest.raises(ExperimentError, match="cannot read"):
        experiment.load(m)
    m.write_text(good.replace("base-rate.json", "../../etc/hosts"))
    with pytest.raises(ExperimentError, match="outside"):
        experiment.load(m)
    for old, new, frag in (("seed = 11\n", "", "missing key 'seed'"), ("chain_sd = 0.3", "chain_sd = -1", "chain_sd"), ("{ ref = 0.1 }", "{ nope = 0.6 }", "effect"),
                           ("invalid_rate = 0.03", "invalid_rate = 1.5", "invalid_rate"), ("seed = 11", "seed = 11\nwhat = 1", "unknown key"),
                           ("seed = 11", 'seed = 11\nreports = ["bayes"]', "reports"), ("leak_rate = 0.02", "leak_rate = 2", "leak_rate")):
        m.write_text(good.replace(old, new))
        with pytest.raises(ExperimentError, match=frag):
            experiment.load(m)


def test_a_cited_file_that_is_not_a_pilot_output_is_refused_at_rehearsal(new_exp):
    e = new_exp("badrate")
    Path(e.m["rehearsal"]["base_rate"]).write_text("[]")
    with pytest.raises(ExperimentError, match="base-rate file"):
        exp_rehearsal.read_base_rate(e)


# ---------- the hooks ----------
def test_broken_analysis_canaries_are_required(rw):
    e, bin = rw
    with_hooks(e, TEMPLATE_HOOKS[:TEMPLATE_HOOKS.index("rehearsal_broken")])
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert rec["passed"] is False and any("rehearsal_broken" in p and "template" in p for p in rec["problems"])
    with_hooks(e, TEMPLATE_HOOKS + "\nrehearsal_broken = {}\n")
    assert any("rehearsal_broken" in p for p in exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)["problems"])


def test_no_decision_hook_fails_the_rehearsal(rw):
    e, bin = rw
    with_hooks(e, "")
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert rec["passed"] is False and any("no rehearsal_decide" in p and "prereg_checks_template.py" in p for p in rec["problems"]) and rec["hooks"] == {"decide": False, "broken": []}


def test_a_hook_that_cannot_tell_effect_from_none_fails_its_canaries(rw):
    e, bin = rw
    with_hooks(e, "def rehearsal_decide(rows, manifest, rng):\n    return {'reject': True, 'positive': True}\n\n\nrehearsal_broken = {'x': lambda rows, manifest, rng: {'reject': True, 'positive': True}}\n")
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert rec["passed"] is False and any("canary sign_flipped was not caught" in p for p in rec["problems"]) and any("canary broken_analysis:x was not caught" in p for p in rec["problems"])


def test_a_malformed_hook_result_is_a_refusal(rw):
    e, bin = rw
    with_hooks(e, "def rehearsal_decide(rows, manifest, rng):\n    return {'reject': 1}\n\n\nrehearsal_broken = {'x': lambda r, m, g: {}}\n")
    with pytest.raises(ExperimentError, match="must return"):
        exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)


def test_partial_ledgers_are_never_complete_and_a_writer_phase_cut_is_not_tested(rw):
    e, bin = rw
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert rec["passed"], rec["problems"]
    assert rec["diagnosis"]["partial"]["50%"]["incomplete_rate"] == 1.0 and set(rec["diagnosis"]["partial"]) == {"50%", "random stop"}
    assert rec["diagnosis"]["balance"]["random stop"]
    e.m["arm"][1].update(chains=2, writers_per_chain=2)   # four writer runs ahead of the readers
    e._plan = None
    with_hooks(e, "def rehearsal_decide(rows, manifest, rng):\n    return {'reject': False, 'positive': False}\n\n\nrehearsal_broken = {'x': lambda r, m, g: {'reject': True, 'positive': True}}\n")
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert any("ran a test on a ledger cut inside the writer phase" in p for p in rec["problems"])


def test_reported_quantities_need_the_hook_to_supply_them(rw):
    e, bin = rw
    e.m["rehearsal"]["reports"] = ["holm", "ci"]
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert any("did not return 'family_reject'" in p for p in rec["problems"]) and any("did not return 'ci_covers'" in p for p in rec["problems"])
    assert rec["not_applicable"] == [] and rec["reports"] == ["ci", "holm"]
    with_hooks(e, '''def rehearsal_decide(rows, manifest, rng):
    if len(rows) < 5:
        return {"incomplete": True}
    return {"reject": False, "positive": False, "family_reject": False, "ci_covers": True, "ci_open": False}


rehearsal_broken = {"x": lambda rows, manifest, rng: {"reject": True, "positive": True, "family_reject": True, "ci_covers": False, "ci_open": True}}
''')
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert {"family_reject", "ci_covers", "ci_open"} <= set(rec["diagnosis"]["rates"]) and any(r["rule"].startswith("Holm family error") for r in rec["rules"])
    assert rec["diagnosis"]["rates"]["ci_covers"]["effect"] == 1.0
    assert exp_rehearsal.rehearse(rw[0].__class__(dict(e.m, rehearsal=dict(e.m["rehearsal"], reports=[])), e.p), bin, sims=S, db_sims=1)["not_applicable"] == ["holm", "ci"]


def test_records_hold_no_absolute_path(rw, tmp_path):
    e, bin = rw
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert str(tmp_path) not in json.dumps(rec) and "/private" not in json.dumps(rec)
    assert exp_rehearsal._clean("refused /var/folders/x/y.db: no, see scripts/stage_c/a.py and <path>") == "refused <path>: no, see scripts/stage_c/a.py and <path>"


def test_only_the_rehearsal_passes_counts_to_verify():
    """The public `verify` always uses the real run store; the injectable form is private and only exp_rehearsal imports it."""
    users = {p.name for p in STAGE.glob("*.py") if re.search(r"\b_verify\(|counts=", p.read_text()) and not p.name.startswith("test_") and p.name != "conftest.py"}
    assert users == {"exp_verify.py", "exp_rehearsal.py"}, users
    import exp_verify
    assert "counts" not in exp_verify.verify.__code__.co_varnames[:exp_verify.verify.__code__.co_argcount]


def test_rehearse_cli_writes_the_record_prints_the_diagnosis_and_the_kept_path(rw, capsys, monkeypatch):
    e, bin = rw
    monkeypatch.setenv("GRUESIGHT_BIN", str(bin))
    monkeypatch.setattr(exp_rehearsal, "SIMS", dict(S))
    monkeypatch.setattr("sys.argv", ["experiment.py", "rehearse", e.manifest_path, "--keep"])
    with pytest.raises(SystemExit) as x:
        exec(compile(open(experiment.__file__).read(), experiment.__file__, "exec"), {"__name__": "__main__", "__file__": experiment.__file__})
    out = capsys.readouterr().out
    rec = json.loads((Path(e.manifest_path).parent / "rehearsal.json").read_text())
    assert x.value.code == 0 and "rehearsal of %s: PASSED" % e.id in out and "| reject |" in out and rec["sims"]["effect"] == 40
    assert re.search(r"scratch workspace kept at \S+", out) and os.path.exists(exp_rehearsal.last_scratch)
    import shutil
    shutil.rmtree(exp_rehearsal.last_scratch)
    assert str(Path(e.manifest_path).parent) not in json.dumps(rec), "no absolute path in the record"


# ---------- the freeze ----------
def test_a_real_rehearsal_record_satisfies_the_freeze(fz):
    assert exp_rehearsal.problems(fz.exp) == []
    rec = json.loads((fz.root / "st" / "rehearsal.json").read_text())
    assert rec["passed"] and {c["name"] for c in rec["canaries"]} >= set(exp_rehearsal.STRUCTURAL) | set(exp_rehearsal.DECISION) | {"broken_analysis:always_reject"}
    assert fz.freeze()


def test_freeze_refuses_without_rehearsal(fz):
    for name in ("rehearsal.json", "plumbing.json"):
        (fz.root / "st" / name).unlink()
    fz.commit()
    with pytest.raises(ExperimentError) as e:
        fz.freeze()
    assert "rehearsal.json: missing" in str(e.value) and "plumbing.json: missing" in str(e.value)


def test_a_hand_written_record_with_one_canary_named_fixture_is_refused(fz):
    path = fz.root / "st" / "rehearsal.json"
    rec = json.loads(path.read_text())
    hand = {k: rec[k] for k in ("format", "experiment", "manifest_sha256", "plan_sha256", "code", "checks_sha256", "sims", "seed", "problems", "passed", "hooks", "rehearsal")}
    hand.update(canaries=[{"name": "fixture", "kind": "decision", "caught": True, "detail": ""}], db={"sims": {w: 0 for w in exp_rehearsal.WORLDS}, "shapes": [], "rows": 0},
                diagnosis={"rates": {}}, rules=[], reports=[])
    path.write_text(exp_ledger.canon(hand))
    fz.commit()
    with pytest.raises(ExperimentError) as e:
        fz.freeze()
    msg = str(e.value)
    for frag in ("has no canary labels_shuffled_in_ledger", "has no canary sign_flipped", "has no canary broken_analysis:always_reject", "put no sharp_null simulation through the real insert",
                 "no simulation holding a ok_reader row", "has no reject rate for sharp_null", "no partial-ledger column", "records no pass rules"):
        assert frag in msg, (frag, msg)


@pytest.mark.parametrize("change,frag", [
    (lambda r: dict(r, manifest_sha256="0" * 64), "different manifest_sha256"),
    (lambda r: dict(r, plan_sha256="0" * 64), "different plan_sha256"),
    (lambda r: dict(r, checks_sha256="0" * 64), "different checks_sha256"),
    (lambda r: dict(r, rehearsal={"base_rate_sha256": "0" * 64}), "different base-rate sha256"),
    (lambda r: dict(r, canaries=[dict(c, caught=False) if c["name"] == "sign_flipped" else c for c in r["canaries"]]), "failed canary: sign_flipped"),
    (lambda r: dict(r, canaries=[c for c in r["canaries"] if c["name"] != "leak_row_kept"]), "has no canary leak_row_kept"),
    (lambda r: dict(r, sims={"sharp_null": 10, "weak_null": 60, "effect": 60}), "fewer than the required 60"),
    (lambda r: dict(r, db=dict(r["db"], sims=dict(r["db"]["sims"], effect=0))), "put no effect simulation through the real insert"),
    (lambda r: dict(r, db=dict(r["db"], shapes=["ok_reader"])), "holding a zero_step row"),
    (lambda r: dict(r, rules=[dict(r["rules"][0], passed=False)] + r["rules"][1:]), "pass rule failed"),
    (lambda r: dict(r, rules=[]), "no pass rules"),
    (lambda r: dict(r, reports=["holm"]), "differ from the manifest"),
    (lambda r: dict(r, passed=False, problems=["pass rule failed"]), "did not pass"),
    (lambda r: dict(r, code={"files": 1, "sha256": "0" * 64}), "different code"),
    (lambda r: dict(r, experiment="g/other"), "different experiment"),
    (lambda r: dict(r, diagnosis=[]), "malformed"),
    (lambda r: dict(r, canaries="nope"), "malformed"),
    (lambda r: {k: v for k, v in r.items() if k != "db"}, "malformed"),
])
def test_freeze_refuses_a_stale_incomplete_or_malformed_rehearsal(fz, change, frag):
    path = fz.root / "st" / "rehearsal.json"
    path.write_text(exp_ledger.canon(change(json.loads(path.read_text()))))
    fz.commit()
    with pytest.raises(ExperimentError, match=re.escape(frag)):
        fz.freeze()


def test_freeze_refuses_a_checks_file_without_broken_variants_or_changed_after_the_rehearsal(fz):
    fz.write("st/prereg_checks.py", CHECKS[:CHECKS.index("rehearsal_broken")])
    fz.commit()
    with pytest.raises(ExperimentError) as e:
        fz.freeze()
    assert "rehearsal_broken is missing or empty" in str(e.value) and "different checks_sha256" in str(e.value)


def test_freeze_refuses_a_stale_or_unevidenced_plumbing_record(fz):
    path = fz.root / "st" / "plumbing.json"
    good = json.loads(path.read_text())
    for change, frag in ((dict(code={"files": 1, "sha256": "0" * 64}), "different code files"), (dict(passed=False), "does not say passed"), (dict(records_sha256=None), "does not say passed")):
        path.write_text(exp_ledger.canon(dict(good, **change)))
        fz.commit()
        with pytest.raises(ExperimentError, match=frag):
            fz.freeze()
    path.write_text(exp_ledger.canon({"format": 1, "passed": True, "code": good["code"]}))   # a constant with nothing behind it
    fz.commit()
    with pytest.raises(ExperimentError, match="records_sha256"):
        fz.freeze()


def test_a_changed_stage_c_file_makes_the_rehearsal_stale(fz):
    fz.write("scripts/stage_c/a.py", "x = 2\n")
    fz.commit()
    with pytest.raises(ExperimentError, match="different code"):
        fz.freeze()


def test_freeze_without_rehearsal_table_and_the_exploratory_exemption(fz, new_exp):
    m = Path(fz.exp.manifest_path)
    m.write_text(m.read_text().split("[rehearsal]")[0])
    assert exp_gates.rehearsal_problems(experiment.load(m)) == ["the manifest has no [rehearsal] table (a frozen experiment is rehearsed)"]
    ex = new_exp("expl")
    ex.m["exploratory"] = True
    assert exp_gates.rehearsal_problems(ex) == []


def test_a_plumbing_manifest_needs_neither_record_to_freeze(fz, new_exp):
    """The circle: a plumbing run must be a real frozen run, but the freeze requires a plumbing record. `plumbing = true` skips exactly those two records."""
    for name in ("rehearsal.json", "plumbing.json"):
        (fz.root / "st" / name).unlink()
    assert exp_gates.rehearsal_problems(fz.exp)   # a real manifest still needs them
    pl = new_exp("twin")
    pl.m["plumbing"] = True
    assert exp_gates.rehearsal_problems(pl) == [] and exp_rehearsal.problems(pl) == []
    m = Path(fz.exp.manifest_path)
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\nplumbing = true\nexploratory = true\n", 1))
    with pytest.raises(ExperimentError, match="exploratory"):
        experiment.load(m)


def test_plumbing_refuses_a_real_frozen_run_as_evidence(fz, fake_bin, tmp_path, monkeypatch):
    bin = fake_bin({CK_ID: plumbing_counts(0), **{run_id(i): plumbing_counts(i) for i in range(1, 12)}})
    monkeypatch.setenv("GRUESIGHT_BIN", str(bin))
    pe, m = plumbing_run(tmp_path / "pw8", bin)
    try:
        Path(m).write_text(Path(m).read_text().replace("plumbing = true\n", ""))
        with pytest.raises(ExperimentError, match="not a plumbing manifest"):
            exp_rehearsal.write_plumbing(fz.exp, pe.workspace, m, experiment.load)
    finally:
        pe.close()


def test_the_freeze_pins_the_rehearsal_and_plumbing_records(fz):
    record, _ = fz.freeze()
    assert {"repo:st/rehearsal.json", "repo:st/plumbing.json", "repo:st/base-rate.json"} <= set(record["pins"])
    assert str(fz.root) not in (fz.root / "st" / "rehearsal.json").read_text()


# ---------- the plumbing record is written from evidence ----------
def test_plumbing_record_comes_from_a_sealed_complete_experiment(fz, fake_bin, tmp_path, monkeypatch):
    bin = fake_bin({CK_ID: plumbing_counts(0), **{run_id(i): plumbing_counts(i) for i in range(1, 12)}})
    monkeypatch.setenv("GRUESIGHT_BIN", str(bin))
    pe, m = plumbing_run(tmp_path / "pw1", bin)
    try:
        sha = exp_rehearsal.write_plumbing(fz.exp, pe.workspace, m, experiment.load)
        rec = json.loads((fz.root / "st" / "plumbing.json").read_text())
        assert rec["records_sha256"] == exp_ledger.sealed_snapshot(pe)[1] and rec["code"] == exp_rehearsal.code_pin() and rec["passed"] and sha
    finally:
        pe.close()
    pe, m = plumbing_run(tmp_path / "pw2", bin, seal=False)
    try:
        with pytest.raises(ExperimentError, match="not sealed"):
            exp_rehearsal.write_plumbing(fz.exp, pe.workspace, m, experiment.load)
    finally:
        pe.close()
    pe, m = plumbing_run(tmp_path / "pw3", bin, pins={"repo:scripts/stage_c/a.py": {"what": "code", "root": "repo", "path": "scripts/stage_c/a.py", "sha256": "0" * 64}})
    try:
        with pytest.raises(ExperimentError, match="different stage_c files"):
            exp_rehearsal.write_plumbing(fz.exp, pe.workspace, m, experiment.load)
    finally:
        pe.close()


def test_plumbing_refuses_a_run_of_another_plan_shape(fz, fake_bin, tmp_path, monkeypatch):
    bin = fake_bin({CK_ID: plumbing_counts(0), **{run_id(i): plumbing_counts(i) for i in range(1, 12)}})
    monkeypatch.setenv("GRUESIGHT_BIN", str(bin))
    pe, m = plumbing_run(tmp_path / "pw4", bin)
    try:
        other = Path(fz.exp.manifest_path)
        other.write_text(other.read_text().replace("chains = 1\nwriters_per_chain = 1\nwriter_config = \"arms/learn.toml\"\n", ""))   # no chains: another shape
        with pytest.raises(ExperimentError, match="plan shape"):
            exp_rehearsal.write_plumbing(experiment.load(other), pe.workspace, m, experiment.load)
    finally:
        pe.close()


def test_plumbing_cli_needs_its_evidence(fz, capsys, monkeypatch):
    monkeypatch.setattr("sys.argv", ["experiment.py", "plumbing", fz.exp.manifest_path])
    with pytest.raises(SystemExit) as x:
        exec(compile(open(experiment.__file__).read(), experiment.__file__, "exec"), {"__name__": "__main__", "__file__": experiment.__file__})
    assert x.value.code == 2, "no `passed: true` without --from"


# ---------- what the plumbing record accepts ----------
def test_plumbing_refuses_an_exploratory_experiment_as_evidence(fz, fake_bin, tmp_path, monkeypatch):
    bin = fake_bin({CK_ID: plumbing_counts(0), **{run_id(i): plumbing_counts(i) for i in range(1, 12)}})
    monkeypatch.setenv("GRUESIGHT_BIN", str(bin))
    pe, m = plumbing_run(tmp_path / "pw5", bin)
    try:
        Path(m).write_text(Path(m).read_text().replace("prereg =", "exploratory = true\nprereg ="))
        with pytest.raises(ExperimentError, match="exploratory|freeze|sealed"):
            exp_rehearsal.write_plumbing(fz.exp, pe.workspace, m, experiment.load)
    finally:
        pe.close()


def test_plumbing_refuses_a_frozen_run_with_another_reader_count(fz, fake_bin, tmp_path, monkeypatch):
    bin = fake_bin({CK_ID: plumbing_counts(0), **{run_id(i): plumbing_counts(i) for i in range(1, 12)}})
    monkeypatch.setenv("GRUESIGHT_BIN", str(bin))
    pe, m = plumbing_run(tmp_path / "pw6", bin)
    try:
        other = Path(fz.exp.manifest_path)
        other.write_text(other.read_text().replace("readers = 2\n[[arm]]\nid = \"ref\"", "readers = 3\n[[arm]]\nid = \"ref\"", 1))
        with pytest.raises(ExperimentError, match="plan shape"):
            exp_rehearsal.write_plumbing(experiment.load(other), pe.workspace, m, experiment.load)
    finally:
        pe.close()


def test_plumbing_refuses_evidence_whose_freeze_record_changed(fz, fake_bin, tmp_path, monkeypatch):
    bin = fake_bin({CK_ID: plumbing_counts(0), **{run_id(i): plumbing_counts(i) for i in range(1, 12)}})
    monkeypatch.setenv("GRUESIGHT_BIN", str(bin))
    pe, m = plumbing_run(tmp_path / "pw7", bin)
    try:
        fp = Path(exp_ledger.freeze_path(pe))
        fp.write_text(fp.read_text().replace('"claims"', '"claims"', 1) + " ")
        with pytest.raises(ExperimentError, match="freeze"):
            exp_rehearsal.write_plumbing(fz.exp, pe.workspace, m, experiment.load)
    finally:
        pe.close()


def _tamper(fz, f):
    path = fz.root / "st" / "rehearsal.json"
    path.write_text(exp_ledger.canon(f(json.loads(path.read_text()))))
    fz.commit()


@pytest.mark.parametrize("change,frag", [
    (lambda r: dict(r, canaries=[dict(c, caught=None) if c["name"] == "sign_flipped" else c for c in r["canaries"]]), "failed canary: sign_flipped"),
    (lambda r: dict(r, canaries=[dict(c, caught=0) if c["name"] == "sign_flipped" else c for c in r["canaries"]]), "failed canary: sign_flipped"),
    (lambda r: dict(r, hooks=dict(r["hooks"], decide=1)), "no rehearsal_decide"),
    (lambda r: dict(r, thresholds=dict(r["thresholds"], fpr_band=[0.5, 0.6])), "pass thresholds"),
    (lambda r: {k: v for k, v in r.items() if k != "thresholds"}, "pass thresholds")])
def test_freeze_is_strict_about_canaries_hooks_and_thresholds(fz, change, frag):
    _tamper(fz, change)
    with pytest.raises(ExperimentError, match=re.escape(frag)):
        fz.freeze()


def test_a_record_made_under_patched_thresholds_is_refused_under_the_real_ones(fz, monkeypatch):
    path = fz.root / "st" / "rehearsal.json"
    assert json.loads(path.read_text())["thresholds"]["fpr_band"] == [0.0, 1.0]   # the fast fixture's
    monkeypatch.setattr(exp_rehearsal, "FPR_BAND", (0.03, 0.07))
    monkeypatch.setattr(exp_rehearsal, "CLEAR_NULL_MAX", 0.07)
    with pytest.raises(ExperimentError, match="pass thresholds"):
        fz.freeze()


def test_simulate_itself_reports_a_failed_pass_rule_under_the_production_thresholds(rw, monkeypatch):
    e, bin = rw
    monkeypatch.setattr(exp_rehearsal, "FPR_BAND", (0.03, 0.07))
    monkeypatch.setattr(exp_rehearsal, "CLEAR_NULL_MAX", 0.07)
    assert exp_rehearsal.HOLM_MAX == 0.065
    always = "def rehearsal_decide(rows, manifest, rng):\n    return {'reject': True, 'positive': True}\n\n\nrehearsal_broken = {'x': lambda r, m, g: {'reject': False, 'positive': False}}\n"
    with_hooks(e, always)
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert rec["passed"] is False and any(p.startswith("pass rule failed: reject rate under sharp_null") for p in rec["problems"])
    e.m["rehearsal"]["reports"] = ["holm"]
    with_hooks(e, "def rehearsal_decide(rows, manifest, rng):\n    return {'reject': False, 'positive': True, 'family_reject': True}\n\n\n"
                  "rehearsal_broken = {'x': lambda r, m, g: {'reject': True, 'positive': True, 'family_reject': False}}\n")
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert any(p.startswith("pass rule failed: Holm family error under sharp_null") for p in rec["problems"])
    with_hooks(e, "def rehearsal_decide(rows, manifest, rng):\n    return {'reject': 0.05 > rng.random(), 'positive': True, 'clear_null': True}\n\n\n"
                  "rehearsal_broken = {'x': lambda r, m, g: {'reject': True, 'positive': False, 'clear_null': False}}\n")
    rec = exp_rehearsal.rehearse(e, bin, sims=S, db_sims=1)
    assert any(p.startswith("pass rule failed: clear-null rate") for p in rec["problems"])
