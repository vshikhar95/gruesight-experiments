"""Study gates (docs/study-gates.md): the plan checks that belong to the rig itself."""
import collections, json
from pathlib import Path

import pytest

import experiment
from conftest import make_world
from exp_db import ExperimentError


def manifest(tmp_path, order=None, a=24, b=7, chains=3):
    m = make_world(tmp_path)
    t = m.read_text().replace("readers = 2\n[[arm]]", "readers = %d\n[[arm]]" % a, 1).replace("readers = 2\nchains = 1", "readers = %d\nchains = %d" % (b, chains))
    t = t.replace("seed_order = 7\n", "seed_order = 7\n" + ('order = "%s"\n' % order if order else ""))
    m.write_text(t)
    return m


def readers(m):
    return [r for r in experiment.load(m).plan_rows() if r["role"] == "reader"]


def test_order_balanced(tmp_path):
    """gates section 5's check, run on the real plan with counts 24 and 7."""
    rs = readers(manifest(tmp_path, "balanced"))
    want = collections.Counter(r["arm"] for r in rs)
    assert want == {"none": 24, "ref": 7}
    seen, chains = collections.Counter(), collections.Counter()
    for k, r in enumerate(rs, 1):
        seen[r["arm"]] += 1
        if r["chain"]:
            chains[r["chain"]] += 1
        for arm, n in want.items():
            assert abs(seen[arm] - k * n / len(rs)) <= 1, (k, arm, dict(seen))
        if chains:
            assert max(chains.values()) - min(chains.get(i, 0) for i in (1, 2, 3)) <= 1, (k, dict(chains))


def test_order_balanced_is_reproducible(tmp_path):
    m = manifest(tmp_path, "balanced")
    assert readers(m) == readers(m)


def test_shuffled_is_not_balanced_and_is_the_default(tmp_path):
    """A manifest with no order key plans exactly as order = "shuffled" (today's plan), and that differs from balanced."""
    d = readers(manifest(tmp_path / "d"))
    s = readers(manifest(tmp_path / "s", "shuffled"))
    strip = lambda rs: [{k: v for k, v in r.items() if k != "manifest_sha256"} for r in rs]
    assert strip(d) == strip(s)
    assert [r["arm"] for r in d] != [r["arm"] for r in readers(manifest(tmp_path / "b", "balanced"))]
    # today's chain assignment: the reader's index before the shuffle
    assert all(r["chain"] == (int(r["nb"].split("-r")[1].split(".")[0]) - 1) % 3 + 1 for r in d if r["arm"] == "ref")


def test_unknown_order_refused(tmp_path):
    with pytest.raises(ExperimentError, match="order must be"):
        experiment.load(manifest(tmp_path, "interleaved"))


# ---- verify and the gates ----
import copy, os, sqlite3, stat, subprocess, sys

import exp_ledger, exp_verify
from conftest import run_id

HEX = "ab" * 32


def counts_for(i, steps=40):
    return {"steps": steps, "ticks": 2210, "deaths": 2, "end_reason": "step_budget", "transport": "mcp", "step_grain": "call", "first_death_step": 14,
            "episodes": [{"steps": 14, "ticks": 610, "end": "terminated", "outcome": "death"}], "run_sha256": "%064x" % i, "turns_sha256": "%064x" % (i + 1000)}


def good_rows(exp):
    """One complete ledger row per plan row, each matching counts_for(idx)."""
    out = []
    for p in exp.plan_rows():
        c = counts_for(p["idx"])
        r = {k: p[k] for k in ("idx", "arm", "role", "chain", "seq", "checkpoint", "config_sha256", "nb_src", "step_budget", "manifest_sha256") if p[k] is not None}
        r.update(c, status="ok", run_id=run_id(p["idx"]), model="haiku", freeze_sha=exp_ledger.freeze_sha(exp), binary_sha256=HEX, launcher_sha256=HEX, surface_sha256=HEX, prompt_sha256=HEX, cost=0.1)
        out.append(r)
    return out


@pytest.fixture
def vw(started, fake_bin):
    """(exp, rows, bin): a started experiment, a complete ledger of rows and a binary that agrees with it."""
    rows = good_rows(started)
    return started, rows, fake_bin({r["run_id"]: counts_for(r["idx"]) for r in rows})


def vstate(exp, rows, sha="0" * 64, events=()):
    """The state `verify` takes (rows, sha, seal events, experiments row), with the given rows and a made-up sha; the experiments row is real."""
    return rows, sha, list(events), exp_ledger.snapshot_state(exp)[3]


def run_verify(exp, rows, bin):
    return exp_verify.verify(exp, vstate(exp, rows), bin)


def checks(v):
    return sorted(((f.check, f.idx) for f in v.findings), key=str)


def test_verify_complete_and_counts(vw):
    exp, rows, bin = vw
    v = run_verify(exp, rows, bin)
    assert (v.verdict, v.findings, v.missing) == ("complete", [], []) and v.complete
    full = lambda n: {"planned": n, "present": n, "kept": n, "excluded": {}}
    assert v.counts == {"ref": {"writer": full(1), "reader": full(2)}, "none": {"reader": full(2)}}
    assert json.loads(json.dumps(v.to_dict()))["verdict"] == "complete"


def test_verify_blocks_a_row_with_a_run_and_no_prompt_hash(vw):
    """The relay always records prompt_sha256; a hand-built row of a real experiment that has a run id and none is a blocking finding."""
    exp, rows, bin = vw
    r2 = copy.deepcopy(rows)
    del r2[1]["prompt_sha256"]
    v = run_verify(exp, r2, bin)
    assert ("prompt", 2) in checks(v) and v.verdict == "incomplete"


def test_verify_checks_budget_grain_and_endings(vw, fake_bin):
    exp, rows, bin = vw
    # steps above the budget, the run store agreeing with the row
    r2 = copy.deepcopy(rows)
    r2[1]["steps"] = 41
    b = fake_bin({r["run_id"]: counts_for(r["idx"], steps=r["steps"]) for r in r2})
    assert ("budget", 2) in checks(run_verify(exp, r2, b))
    # steps below the budget while the run says step_budget
    r2 = copy.deepcopy(rows)
    r2[2]["steps"] = 39
    b = fake_bin({r["run_id"]: counts_for(r["idx"], steps=r["steps"]) for r in r2})
    assert ("budget", 3) in checks(run_verify(exp, r2, b))
    # endings: turn_cap, closed_by_harness, adapter_failed, quit and a missing one each block (the verdict is incomplete) unless the manifest excludes `ended_early`
    for why in ("turn_cap", "closed_by_harness", "adapter_failed", "quit", None):
        r2 = copy.deepcopy(rows)
        r2[3]["end_reason"] = why
        cs = {r["run_id"]: counts_for(r["idx"]) for r in r2}
        cs[r2[3]["run_id"]]["end_reason"] = why
        v = run_verify(exp, r2, fake_bin(cs))
        assert ("ending", 4) in checks(v) and v.verdict == "incomplete", why
    # the goal, a loss and the ticks are ends of the game: no finding, though the run has fewer steps than its budget; more steps than that still block
    for why in ("goal_reached", "lost", "tick_budget"):
        for steps, bad in ((7, False), (41, True)):
            r2 = copy.deepcopy(rows)
            r2[3].update(end_reason=why, steps=steps)
            cs = {r["run_id"]: counts_for(r["idx"], steps=r["steps"]) for r in r2}
            cs[r2[3]["run_id"]]["end_reason"] = why
            v = run_verify(exp, r2, fake_bin(cs))
            assert ("ending", 4) not in checks(v) and (("budget", 4) in checks(v)) is bad, (why, steps)
    # grain, transport and surface: one per arm
    for k, other in (("step_grain", "input"), ("transport", "cli"), ("surface_sha256", "cd" * 32)):
        r2 = copy.deepcopy(rows)
        r2[3][k] = other   # idx 4 is a "none" reader, and the run store says the same
        cs = {r["run_id"]: counts_for(r["idx"]) for r in r2}
        if k != "surface_sha256":   # the ledger alone holds the surface
            cs[r2[3]["run_id"]][k] = other
        v = run_verify(exp, r2, fake_bin(cs))
        assert [f.check for f in v.findings] == ["uniformity"] and k in v.findings[0].message and v.verdict == "incomplete", k


def test_an_arms_writers_and_readers_may_have_their_own_surface(vw, fake_bin):
    """Uniformity is per arm AND role: a chain's writers run the arm's writer config (their own tools), its readers the reader config."""
    exp, rows, bin = vw
    r2 = copy.deepcopy(rows)
    writers = [r for r in r2 if r["role"] == "writer"]
    assert writers and all(r["arm"] == "ref" for r in writers)
    for r in writers:
        r["surface_sha256"] = "cd" * 32
    assert not [f for f in run_verify(exp, r2, bin).findings if f.check == "uniformity"]
    readers = [r for r in r2 if r["role"] == "reader" and r["arm"] == "ref"]
    readers[0]["surface_sha256"] = "ef" * 32
    assert [f for f in run_verify(exp, r2, bin).findings if f.check == "uniformity"], "two readers of one arm still must agree"


def test_two_runs_of_one_arm_and_role_with_different_prompts_block(vw):
    """The prompt a player reads is pinned like the surface: one `prompt_sha256` per arm and role over the kept rows."""
    exp, rows, bin = vw
    r2 = copy.deepcopy(rows)
    for r in r2:
        r["prompt_sha256"] = "11" * 32
    assert not [f for f in run_verify(exp, r2, bin).findings if f.check == "uniformity"], "writers and readers may have their own prompt, and every run of one arm and role the same"
    readers = [r for r in r2 if r["role"] == "reader" and r["arm"] == "none"]
    readers[0]["prompt_sha256"] = "22" * 32
    v = run_verify(exp, r2, bin)
    assert [(f.check, f.severity) for f in v.findings] == [("uniformity", "blocking")] and "prompt_sha256" in v.findings[0].message and v.verdict == "incomplete"
    readers[0]["prompt_sha256"] = None   # a row with no prompt hash beside rows that have one is a mix too
    assert any("prompt_sha256" in f.message for f in run_verify(exp, r2, bin).findings)


def test_transport_and_grain_are_compared_over_every_row_with_a_run_id(vw, fake_bin):
    """An excluded (here: zero-step and leak) or replaced row cannot hide a session played on another transport: it still counts for transport and step grain."""
    exp, rows, bin = vw
    for k, other in (("transport", "cli"), ("step_grain", "input")):
        r2 = copy.deepcopy(rows)
        r2[3][k] = other
        r2[3]["leak_hits"] = 2   # excluded as a leak (and so not kept)...
        cs = {r["run_id"]: counts_for(r["idx"]) for r in r2}
        cs[r2[3]["run_id"]][k] = other
        v = run_verify(exp, r2, fake_bin(cs))
        assert any(f.check == "uniformity" and k in f.message for f in v.findings), (k, [f.message for f in v.findings])   # ...yet the mix is found
    r2 = copy.deepcopy(rows)   # a row with no run id (a run that never started) has no transport to compare
    r2[3]["run_id"], r2[3]["status"], r2[3]["transport"] = None, "INVALID_adapter", "cli"
    assert not [f for f in run_verify(exp, r2, bin).findings if f.check == "uniformity"]


def test_the_model_a_row_records_is_checked_against_the_guard(vw):
    """`model` is what the child's result says ran; verify's guard check is a substring one, as the relay's own (every model that ran must contain guards.model)."""
    exp, rows, bin = vw
    for model, bad in (("claude-haiku-5-5", False), ("claude-haiku-5-5,claude-haiku-4", False), ("claude-sonnet-5-5", True), ("claude-haiku-5-5,claude-fable-5-2", True), (None, True), ("", True)):
        r2 = copy.deepcopy(rows)
        r2[0]["model"] = model
        assert bool([f for f in run_verify(exp, r2, bin).findings if f.check == "pins"]) is bad, model
    r2 = copy.deepcopy(rows)   # a row that is not ok is already excluded as invalid, and the relay aborted on it
    r2[0]["model"], r2[0]["status"] = "claude-sonnet-5-5", "INVALID_model"
    assert not [f for f in run_verify(exp, r2, bin).findings if f.check == "pins"]


def test_run_counts_gets_the_experiments_workspace_not_the_callers(tmp_path, monkeypatch):
    """The binary's environment names the experiment's workspace explicitly; the caller's GRUESIGHT_WORKSPACE (here another one) never reaches it."""
    import exp_runstore
    seen = tmp_path / "seen"
    b = tmp_path / "gruesight"
    b.write_text('#!/bin/sh\nprintf "%s" "$GRUESIGHT_WORKSPACE" > ' + str(seen) + '\n[ "$1" = schema-sha ] && { echo ' + "ab" * 32 + '; exit 0; }\necho \'' + json.dumps(counts_for(1)) + "'\n")
    b.chmod(0o755)
    monkeypatch.setenv("GRUESIGHT_WORKSPACE", str(tmp_path / "the-callers"))
    assert exp_runstore.run_counts(b, run_id(1), workspace=tmp_path / "the-experiments")["steps"] == 40
    assert seen.read_text() == str(tmp_path / "the-experiments")
    exp_runstore.schema_sha(b, workspace=tmp_path / "other")
    assert seen.read_text() == str(tmp_path / "other")
    with pytest.raises(TypeError):
        exp_runstore.run_counts(b, run_id(1))   # no default: a caller that forgets the workspace fails loudly


def test_counts_match_run_store(vw, fake_bin):
    exp, rows, bin = vw
    for k, bad in (("deaths", 3), ("ticks", 1), ("steps", 39), ("run_sha256", "f" * 64), ("episodes", []), ("first_death_step", None)):
        r2 = copy.deepcopy(rows)
        r2[1][k] = bad
        v = run_verify(exp, r2, bin)
        assert any(f.check == "counts" and f.idx == 2 and k in f.message for f in v.findings) and not v.complete, k
    # the subprocess failing closes the gate: non-zero exit, bad JSON, a missing key, a timeout, a missing binary
    missing_key = {k: v for k, v in counts_for(1).items() if k != "deaths"}
    for bad in ("not json", json.dumps(missing_key), json.dumps([1])):
        b = fake_bin({**{r["run_id"]: counts_for(r["idx"]) for r in rows}, rows[0]["run_id"]: bad})
        assert ("counts", 1) in checks(run_verify(exp, rows, b)), bad
    b = fake_bin({r["run_id"]: counts_for(r["idx"]) for r in rows[1:]})   # run 1 unknown: the script exits non-zero
    v = run_verify(exp, rows, b)
    assert ("counts", 1) in checks(v) and not v.complete
    assert ("counts", 1) in checks(run_verify(exp, rows, bin.parent / "nope"))
    slow = bin.parent / "slow"
    slow.write_text("#!/bin/sh\nsleep 5\n")
    slow.chmod(0o755)
    with pytest.raises(ExperimentError, match="did not run"):
        exp_verify.run_counts(slow, rows[0]["run_id"], workspace=exp.workspace, timeout=0.2)
    assert ("counts", 1) in checks(exp_verify.verify(exp, vstate(exp, rows[:1]), slow, timeout=0.2))


def test_exclusions_agree(vw):
    exp, rows, bin = vw
    m = exp.m
    inv, leak, zero = copy.deepcopy(rows[1]), copy.deepcopy(rows[2]), copy.deepcopy(rows[3])
    inv["status"] = "INVALID_model"
    leak["leak_hits"] = 2
    zero["steps"] = 0
    assert [exp_verify.excluded(r, m) for r in (rows[0], inv, leak, zero)] == [None, "invalid", "leak", "zero_act"]
    assert exp_verify.excluded(dict(rows[0], steps=0), m) is None   # a writer with no steps is not a zero-act reader
    assert exp_verify.excluded(inv, dict(m, exclude=[])) == "invalid" and exp_verify.excluded(leak, dict(m, exclude=[])) is None   # invalid is not a choice
    assert exp_verify.excluded(leak, dict(m, exclude=["leak"])) == "leak" and exp_verify.excluded(zero, dict(m, exclude=["leak"])) is None
    # verify's counts after exclusions are made by the same function
    rr = [rows[0], inv, leak, zero, rows[4]]
    v = run_verify(exp, rr, bin)
    want = collections.Counter(exp_verify.excluded(r, m) for r in rr)
    cells = [c for d in v.counts.values() for c in d.values()]
    assert sum(sum(c["excluded"].values()) for c in cells) == len(rr) - want[None] and sum(c["kept"] for c in cells) == want[None]
    assert sum(c["present"] for c in cells) == 5 and sum(c["planned"] for c in cells) == 5
    assert {k: sum(c["excluded"].get(k, 0) for c in cells) for k in ("invalid", "leak", "zero_act")} == {"invalid": 1, "leak": 1, "zero_act": 1}
    # a leak row left marked ok is a finding of its own
    assert ("leak", 3) in checks(v)


def test_exclusion_rules_are_declared_in_the_manifest(tmp_path):
    m = manifest(tmp_path)
    text = m.read_text()
    assert experiment.load(m).m.get("exclude") is None
    with_exclude = lambda v: text.replace("seed_order = 7\n", "seed_order = 7\nexclude = %s\n" % v)
    m.write_text(with_exclude('["leak"]'))
    assert experiment.load(m).m["exclude"] == ["leak"]
    for bad in ('["leak", "tired"]', '["invalid"]'):
        m.write_text(with_exclude(bad))
        with pytest.raises(ExperimentError, match="exclude"):
            experiment.load(m)


def test_verify_ledger_checks(vw, fake_bin):
    exp, rows, bin = vw
    mut = lambda f, i=1: (lambda r2: (f(r2[i]), r2)[1])(copy.deepcopy(rows))
    assert ("types", 2) in checks(run_verify(exp, mut(lambda r: r.update(cost="0.1")), bin))
    assert ("plan", 2) in checks(run_verify(exp, mut(lambda r: r.update(arm="none")), bin))
    assert ("plan", 2) in checks(run_verify(exp, mut(lambda r: r.update(step_budget=41)), bin))
    assert any(f.check == "plan" for f in run_verify(exp, rows + [dict(rows[0])], bin).findings)   # two rows with one idx
    assert ("pins", 2) in checks(run_verify(exp, mut(lambda r: r.update(manifest_sha256="0" * 64)), bin))
    assert ("pins", 2) in checks(run_verify(exp, mut(lambda r: r.update(model="opus")), bin))
    assert any(f.check == "pins" and "binary_sha256" in f.message for f in run_verify(exp, mut(lambda r: r.update(binary_sha256="cd" * 32)), bin).findings)
    # a missing plan row is incomplete with the idx named, and stopped at the cap when the spend has reached it
    v = run_verify(exp, rows[:-1], bin)
    assert (v.verdict, v.missing, v.findings) == ("incomplete", [5], [])
    v = run_verify(exp, [dict(r, cost=0.5) for r in rows[:-1]], bin)
    assert (v.verdict, v.spend) == ("stopped_at_cap", 2.0)
    # replacements
    fail = dict(rows[0], status="INVALID_adapter")
    rep = dict(rows[0], idx=6, replaces=1, status="ok", run_id=run_id(6))
    b = fake_bin({**{r["run_id"]: counts_for(r["idx"]) for r in rows}, rep["run_id"]: counts_for(1)})
    rep.update(counts_for(1))
    assert run_verify(exp, [fail] + rows[1:] + [rep], b).findings == [], "a good replacement of a failed writer"
    assert any(f.check == "replacement" for f in run_verify(exp, rows + [dict(rep, replaces=None)], b).findings)
    assert any(f.check == "replacement" for f in run_verify(exp, rows + [dict(rep)], b).findings)   # replaces an ok run
    assert any(f.check == "replacement" for f in run_verify(exp, [fail] + rows[1:] + [rep, dict(rep, idx=7)], b).findings)
    # try 2 after a try-1 notebook with two notes
    w2 = dict(rows[0], idx=6, chain_try=2, replaces=1)
    assert not [f for f in run_verify(exp, [dict(fail, notes_written=1)] + rows[1:] + [w2], bin).findings if f.check == "chain_try"]
    assert [f.check for f in run_verify(exp, [dict(fail, notes_written=2)] + rows[1:] + [w2], bin).findings if f.check == "chain_try"]
    # a second try stands in for its first try's writer even when that run was ok (it wrote too few notes): the retry rule, not the failed-run rule
    okfirst = dict(rows[0], notes_written=0)
    b2 = fake_bin({**{r["run_id"]: counts_for(r["idx"]) for r in rows}, rep["run_id"]: counts_for(1)})
    w2ok = dict(rep, idx=6, chain_try=2, replaces=1)
    assert not [f for f in run_verify(exp, [okfirst] + rows[1:] + [w2ok], b2).findings if f.check == "replacement"]
    assert [f for f in run_verify(exp, [okfirst] + rows[1:] + [dict(w2ok, chain_try=None)], b2).findings if f.check == "replacement"], "same try and the run was ok: not a replacement"
    # the rule that replaces a failed writer run keys on note_ok (design D11): an ok run whose note method failed is replaced in its own try
    assert not [f for f in run_verify(exp, [dict(rows[0], note_ok=False)] + rows[1:] + [rep], b2).findings if f.check == "replacement"]


def test_verify_rejected_and_seal(vw, tmp_path):
    exp, rows, bin = vw
    for r in rows:
        exp_ledger.insert_row(exp, r)
    snap = exp_ledger.snapshot_state(exp)
    assert exp_verify.verify(exp, snap, bin).complete
    # a sealed experiment: the snapshot must be the seal's, and verify takes the rows it is given
    sha = exp_ledger.seal(exp)
    sealed = exp_ledger.sealed_state(exp)
    assert exp_verify.verify(exp, sealed, bin).complete
    assert [f.check for f in exp_verify.verify(exp, (snap[0], "0" * 64, sealed[2], sealed[3]), bin).findings] == ["seal"]
    exp_ledger.unseal(exp, "test")
    # rejected.jsonl, the lost row of a run: a finding, and the cost counts as spend
    exp.dir.mkdir(parents=True, exist_ok=True)
    (exp.dir / "rejected.jsonl").write_text(json.dumps({"row": {"cost": 0.25}}) + "\n")
    v = exp_verify.verify(exp, exp_ledger.snapshot_state(exp), bin)
    assert [f.check for f in v.findings] == ["rejected"] and v.verdict == "incomplete" and v.spend == 0.25 + 0.5


def test_verify_cli(vw, tmp_path, fake_bin, monkeypatch):
    exp, rows, bin = vw
    for r in rows:
        exp_ledger.insert_row(exp, r)
    env = dict(os.environ, GRUESIGHT_BIN=str(bin))
    me = os.path.join(os.path.dirname(__file__), "experiment.py")
    run = lambda: subprocess.run([sys.executable, "-I", me, "verify", exp.manifest_path], capture_output=True, text=True, env=env)
    p = run()
    assert p.returncode == 0 and json.loads(p.stdout)["verdict"] == "complete", p.stderr
    env["GRUESIGHT_BIN"] = str(bin.parent / "nope")
    p = run()
    assert p.returncode == 1 and json.loads(p.stdout)["verdict"] == "incomplete"


@pytest.mark.parametrize("exclude", [None, []])
def test_failed_row_with_no_run_is_always_excluded(vw, fake_bin, exclude):
    exp, rows, bin = vw
    exp.m.pop("exclude", None)
    if exclude is not None:
        exp.m["exclude"] = exclude
    bad = {k: v for k, v in rows[3].items() if k not in ("run_id", "steps", "ticks", "deaths", "episodes", "run_sha256", "end_reason", "first_death_step", "transport", "step_grain")}
    bad["status"] = "INVALID_replay"
    v = run_verify(exp, rows[:3] + [bad, rows[4]], bin)
    assert v.verdict == "complete" and v.findings == []
    cell = v.counts["none"]["reader"]
    assert (cell["planned"], cell["present"], cell["kept"], cell["excluded"]) == (2, 2, 1, {"invalid": 1})


def test_a_kept_row_needs_its_run_and_a_known_status(vw):
    exp, rows, bin = vw
    r2 = copy.deepcopy(rows)
    del r2[3]["run_id"]
    v = run_verify(exp, r2, bin)
    assert ("counts", 4) in checks(v) and not v.complete
    r2 = copy.deepcopy(rows)
    r2[3]["status"] = "weird"   # also excluded as invalid, but never silently
    v = run_verify(exp, r2, bin)
    assert ("types", 4) in checks(v) and not v.complete
    with pytest.raises(ExperimentError, match="status"):
        exp_ledger.check_row(dict(rows[0], status="failed"))
    assert all(exp_ledger.check_row(dict(rows[0], status=s)) is None for s in exp_ledger.STATUSES)


def test_replacements_keep_the_planned_config_and_budget(vw, fake_bin):
    exp, rows, bin = vw
    fail = dict(rows[0], status="INVALID_adapter")
    rep = dict(rows[0], idx=6, replaces=1, run_id=run_id(6))
    rep2 = dict(rows[0], idx=7, replaces=6, run_id=run_id(7), status="ok")
    rep = dict(rep, status="INVALID_adapter")
    cs = {r["run_id"]: counts_for(r["idx"]) for r in rows}
    cs[rep["run_id"]] = counts_for(1)
    cs[rep2["run_id"]] = counts_for(1)
    b = fake_bin(cs)
    rr = [fail] + rows[1:] + [rep, rep2]
    for r in (rep, rep2):
        r.update(counts_for(1))
    assert [f for f in run_verify(exp, rr, b).findings if f.severity == "blocking"] == []
    for bad in ({"config_sha256": "0" * 64}, {"step_budget": 41}):
        rr2 = [fail] + rows[1:] + [rep, dict(rep2, **bad)]
        assert ("plan", 7) in checks(run_verify(exp, rr2, b)), bad


def test_replaced_and_excluded_rows_flag_but_kept_rows_block(vw, fake_bin):
    exp, rows, bin = vw
    # a replaced failed writer ended by adapter_failed: flagged, not blocking
    fail = dict(rows[0], status="INVALID_adapter", end_reason="adapter_failed", steps=7)
    rep = dict(rows[0], idx=6, replaces=1)
    cs = {r["run_id"]: counts_for(r["idx"]) for r in rows}
    cs[fail["run_id"]] = dict(counts_for(1), end_reason="adapter_failed", steps=7)
    rep["run_id"] = run_id(6)
    cs[rep["run_id"]] = counts_for(6)
    rep.update(counts_for(6))
    v = run_verify(exp, [fail] + rows[1:] + [rep], fake_bin(cs))
    assert v.verdict == "complete" and {(f.check, f.idx, f.severity) for f in v.findings} == {("ending", 1, "flag"), ("budget", 1, "flag")}
    # a stored count that differs from the run store blocks, whoever the row belongs to
    cs[fail["run_id"]]["deaths"] = 9
    assert ("counts", 1) in checks(run_verify(exp, [fail] + rows[1:] + [rep], fake_bin(cs)))
    # a kept turn_cap row blocks; under ended_early it is excluded and flagged
    tc = copy.deepcopy(rows)
    tc[3]["end_reason"] = "turn_cap"
    cs = {r["run_id"]: counts_for(r["idx"]) for r in tc}
    cs[tc[3]["run_id"]]["end_reason"] = "turn_cap"
    b = fake_bin(cs)
    v = run_verify(exp, tc, b)
    assert ("ending", 4) in checks(v) and not v.complete and any(f.severity == "blocking" for f in v.findings)
    exp.m["exclude"] = ["leak", "zero_act", "ended_early"]
    v = run_verify(exp, tc, b)
    assert v.verdict == "complete" and ("ending", 4) in checks(v) and all(f.severity == "flag" for f in v.findings)
    assert v.counts["none"]["reader"]["excluded"] == {"ended_early": 1} and v.counts["none"]["reader"]["kept"] == 1


def test_rejected_file_problems_block(vw):
    exp, rows, bin = vw
    exp.dir.mkdir(parents=True, exist_ok=True)
    (exp.dir / "rejected.jsonl").mkdir()   # not a regular file
    v = run_verify(exp, rows, bin)
    assert [f.check for f in v.findings] == ["rejected"] and not v.complete


def test_only_a_valid_replacement_marks_a_row_replaced(vw, fake_bin):
    exp, rows, bin = vw
    # a kept turn_cap row, and a planned-idx row that claims to replace it: both are blocking
    tc = copy.deepcopy(rows)
    tc[3]["end_reason"] = "turn_cap"
    tc[4]["replaces"] = tc[3]["idx"]
    cs = {r["run_id"]: counts_for(r["idx"]) for r in tc}
    cs[tc[3]["run_id"]]["end_reason"] = "turn_cap"
    v = run_verify(exp, tc, fake_bin(cs))
    assert not v.complete and ("ending", 4) in checks(v) and ("replacement", 5) in checks(v)
    assert all(f.severity == "blocking" for f in v.findings if (f.check, f.idx) in (("ending", 4), ("replacement", 5)))
    # an invalid replacement (wrong arm) does not make a failed writer replaced
    fail = dict(rows[0], status="INVALID_adapter", end_reason="adapter_failed", steps=7)
    rep = dict(rows[0], idx=6, replaces=1, arm="none", run_id=run_id(6))
    rep.update(counts_for(6))
    cs = {r["run_id"]: counts_for(r["idx"]) for r in rows}
    cs[fail["run_id"]] = dict(counts_for(1), end_reason="adapter_failed", steps=7)
    cs[rep["run_id"]] = counts_for(6)
    v = run_verify(exp, [fail] + rows[1:] + [rep], fake_bin(cs))
    assert ("replacement", 6) in checks(v) and not v.complete
    # the failed writer is excluded (invalid), so its own ending is still only a flag; what blocks is the bad replacement
    assert {f.severity for f in v.findings if f.idx == 1} == {"flag"}


# ---- finish, unseal, analyse (G3 and G4) ----
import exp_export, exp_finish, experiment_analyze

STAGE = os.path.dirname(os.path.abspath(__file__))
ME = os.path.join(STAGE, "experiment.py")


def fill(exp, rows):
    for r in rows:
        exp_ledger.insert_row(exp, r)


def cli(exp, bin, *args):
    env = dict(os.environ, GRUESIGHT_BIN=str(bin))
    return subprocess.run([sys.executable, "-I", ME, *args[:1], exp.manifest_path, *args[1:]], capture_output=True, text=True, env=env)


def status(exp):
    return json.loads((exp.dir / "status.json").read_text())


def events(exp):
    return [e["event"] for e in status(exp)["seal_events"]]


def test_finish_decision_table(vw, fake_bin):
    """verdict -> seal? -> exit status: complete seals (0), stopped_at_cap seals (0), blocking findings and missing rows do not (7)."""
    exp, rows, bin = vw
    # an incomplete experiment: one planned row is missing, nothing is wrong with the others
    fill(exp, rows[:-1])
    p = cli(exp, bin, "finish")
    s = status(exp)
    assert p.returncode == 7 and (s["state"], s["sealed"], s["records_sha256"], s["seal_events"]) == ("incomplete", False, None, []), p.stderr
    assert (s["rows"], s["planned"], s["verify"]["passed"], s["verify"]["verdict"]) == (4, 5, True, "incomplete")
    with pytest.raises(ExperimentError, match="not sealed"):
        exp_ledger.sealed_snapshot(exp)
    # complete
    exp_ledger.insert_row(exp, rows[-1])
    p = cli(exp, bin, "finish")
    s = status(exp)
    assert p.returncode == 0 and (s["state"], s["sealed"], len(s["seal_events"])) == ("complete", True, 1), p.stderr
    sha = exp_ledger.sealed_snapshot(exp)[1]
    assert s["records_sha256"] == sha == s["seal_events"][-1]["records_sha256"]


def test_finish_stopped_at_cap_and_verify_failed(new_exp, fake_bin):
    exp = new_exp("cap")
    exp_ledger.start(exp)
    rows = [dict(r, cost=0.5) for r in good_rows(exp)]
    bin = fake_bin({r["run_id"]: counts_for(r["idx"]) for r in rows})
    fill(exp, rows[:-1])   # 4 rows at 0.5: 2.0 >= 2.0 * 0.8
    p = cli(exp, bin, "finish")
    s = status(exp)
    assert p.returncode == 0 and (s["state"], s["sealed"], s["rows"], s["spend_usd"], s["cap_usd"]) == ("stopped_at_cap", True, 4, 2.0, 2.0), p.stderr
    # verify failed: a stored count the run store does not agree with blocks the seal
    bad = new_exp("bad")
    exp_ledger.start(bad)
    r2 = good_rows(bad)
    r2[1]["deaths"] = 3
    fill(bad, r2)
    b2 = fake_bin({r["run_id"]: counts_for(r["idx"]) for r in good_rows(bad)})
    p = cli(bad, b2, "finish")
    s = status(bad)
    assert p.returncode == 7 and (s["state"], s["sealed"], s["verify"]["passed"]) == ("verify_failed", False, False)
    assert [(f["check"], f["idx"], f["severity"]) for f in s["verify"]["failures"]] == [("counts", 2, "blocking")]
    assert events(bad) == []


def test_finish_is_idempotent_and_unseal_reopens(vw):
    exp, rows, bin = vw
    fill(exp, rows)
    a = exp_finish.finish(exp, bin)
    b = exp_finish.finish(exp, bin)
    assert (a["state"], b["state"], len(b["seal_events"])) == ("complete", "complete", 1)
    assert b["written_at"] != a["written_at"] and b["records_sha256"] == a["records_sha256"], "status.json is rewritten, the seal is not"
    # unseal: an event with the reason, status.json says incomplete and not sealed; a second finish seals again with the same rows
    u = exp_finish.unseal(exp, "raise the cap", bin)
    assert (u["state"], u["sealed"], u["records_sha256"], [e["event"] for e in u["seal_events"]]) == ("incomplete", False, None, ["seal", "unseal"])
    assert u["seal_events"][1]["reason"] == "raise the cap" and "unsealed (raise the cap)" in u["note"] and "verify currently says complete" in u["note"]
    c = exp_finish.finish(exp, bin)
    assert (c["state"], [e["event"] for e in c["seal_events"]]) == ("complete", ["seal", "unseal", "seal"]) and c["records_sha256"] != a["records_sha256"]
    with pytest.raises(ExperimentError, match="reason"):
        exp_finish.unseal(exp, "  ", bin)
    # the CLI
    p = subprocess.run([sys.executable, "-I", ME, "unseal", exp.manifest_path, "--reason", "again"], capture_output=True, text=True, env=dict(os.environ, GRUESIGHT_BIN=str(bin)))
    assert p.returncode == 0 and status(exp)["sealed"] is False and status(exp)["seal_events"][-1]["reason"] == "again", p.stderr


def test_finish_no_seal_verifies_but_never_seals(vw):
    """A crashed relay (exit 2-6) runs `finish --no-seal`: fresh status.json, no seal, and the status says why."""
    exp, rows, bin = vw
    fill(exp, rows)
    p = cli(exp, bin, "finish", "--no-seal")
    s = status(exp)
    assert p.returncode == 0, p.stderr
    assert (s["state"], s["sealed"], s["seal_events"], s["verify"]["verdict"]) == ("complete", False, [], "complete") and "sealing skipped" in s["note"]
    with pytest.raises(ExperimentError, match="not sealed"):
        exp_ledger.sealed_snapshot(exp)
    assert cli(exp, bin, "finish").returncode == 0 and status(exp)["sealed"] is True and status(exp)["note"] is None
    # on a sealed experiment --no-seal leaves the seal as it is and rewrites the file
    assert cli(exp, bin, "finish", "--no-seal").returncode == 0 and status(exp)["sealed"] is True and events(exp) == ["seal"]


def test_verify_makes_no_database_read(vw, real_checks):
    """verify takes everything from the state it is given: with the experiment's connections replaced by ones whose every statement fails, it still passes."""
    exp, rows, bin = vw
    fill(exp, rows)
    state = exp_ledger.snapshot_state(exp)
    exp.close()

    class Dead:
        def __getattr__(self, name):
            raise AssertionError("verify touched the database: %s" % name)
    exp._conn = exp._read_conn = Dead()
    v = exp_verify.verify(exp, state, bin)
    assert v.complete and v.findings == []
    deny = sqlite3.connect(":memory:")
    deny.set_authorizer(lambda *a: sqlite3.SQLITE_DENY)
    exp._conn = exp._read_conn = deny
    assert exp_verify.verify(exp, state, bin).complete
    exp._conn = exp._read_conn = None


def test_finish_refuses_a_record_that_moved_since_it_was_verified(vw):
    exp, rows, bin = vw
    fill(exp, rows)
    sha = exp_ledger.snapshot(exp)[1]
    other = dict(rows[0], idx=6, replaces=1, status="ok")
    assert exp_ledger.snapshot(exp)[1] == sha
    exp_ledger.insert_row(exp, dict(other, run_id=run_id(6)))   # a row appears after the verified snapshot
    with pytest.raises(ExperimentError, match="changed since it was verified"):
        exp_ledger.seal(exp, sha)
    assert not exp_ledger._sealed(exp.conn, exp.id)


def test_finish_with_nothing_to_read_exits_2(new_exp, fake_bin):
    exp = new_exp("unstarted")
    p = cli(exp, fake_bin({}), "finish")
    assert p.returncode == 2 and "not been started" in p.stderr and not (exp.dir / "status.json").exists()


def test_finish_runs_on_every_exit(vw):
    """The Python half of relay.sh's `trap finish EXIT` (test_relay.sh holds the relay-level cases): finish gives the exit status the trap uses."""
    exp, rows, bin = vw
    fill(exp, rows[:2])
    assert cli(exp, bin, "finish").returncode == 7 and status(exp)["state"] == "incomplete", "an exit with rows missing is not sealed"
    fill(exp, rows[2:])
    assert cli(exp, bin, "finish").returncode == 0 and status(exp)["state"] == "complete", "the normal exit"
    # the cap exit is test_finish_stopped_at_cap_and_verify_failed; here, finish after a seal is still 0 (a second exit of the same relay)
    assert cli(exp, bin, "finish").returncode == 0 and events(exp) == ["seal"]


def test_short_chains_replace_too_little(vw):
    exp, rows, bin = vw
    r = [dict(x) for x in rows]
    w = r[0]
    r2 = dict(w, idx=6, chain_try=2, replaces=1, notes_written=1)
    assert exp_finish.short_chains([dict(w, notes_written=3), r2]) == ["ref c1"]
    assert exp_finish.short_chains([dict(r2, notes_written=2)]) == []
    assert exp_finish.short_chains([dict(w, notes_written=0)]) == [], "only replacement chains are listed"
    fill(exp, r)
    assert exp_finish.finish(exp, bin)["short_chains"] == []


def test_status_json_is_replaced_not_appended(vw, monkeypatch):
    exp, rows, bin = vw
    fill(exp, rows[:3])
    exp_finish.finish(exp, bin)
    first = (exp.dir / "status.json").read_bytes()
    assert json.loads(first)["state"] == "incomplete"
    fill(exp, rows[3:])
    exp_finish.finish(exp, bin)
    text = (exp.dir / "status.json").read_text()
    assert json.loads(text)["state"] == "complete" and text.count('"schema"') == 1 and text.endswith("}\n"), "one whole object, nothing appended"
    assert sorted(p.name for p in exp.dir.iterdir() if p.name.startswith(".")) == [], "no temporary file is left"
    # a crash mid-write leaves the old file untouched and no temporary file
    before = (exp.dir / "status.json").read_bytes()
    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("crash")))
        with pytest.raises(OSError):
            exp_finish.write_status(exp, {"schema": 1, "state": "never written"})
    assert (exp.dir / "status.json").read_bytes() == before and sorted(p.name for p in exp.dir.iterdir() if p.name.startswith(".")) == []


def test_status_json_schema(vw):
    exp, rows, bin = vw
    fill(exp, rows)
    s = exp_finish.finish(exp, bin)
    assert set(s) == {"schema", "experiment", "written_at", "state", "verify", "rows", "planned", "rejected", "spend_usd", "cap_usd", "short_chains", "note",
                      "sealed", "records_sha256", "ledger_sha256", "freeze_sha", "seal_events"}
    assert s["experiment"] == exp.id and s["ledger_sha256"] is None and s["rejected"] == 0 and s["spend_usd"] == 0.5 and s["cap_usd"] == 2.0
    assert s["verify"] == {"passed": True, "verdict": "complete", "failures": [],
                           "counts": {"ref": {"writer": 1, "reader": 2, "excluded": 0}, "none": {"reader": 2, "excluded": 0}}}
    assert set(s["seal_events"][0]) == {"n", "event", "at", "records_sha256", "reason"}


def test_no_gate_reads_status_json():
    """status.json is advisory: only exp_finish.py writes it, and nothing in this layer opens it to decide anything."""
    mentions = {p.name for p in Path(STAGE).iterdir() if p.suffix in (".py", ".sh") and not p.name.startswith("test_") and p.name != "conftest.py"
                and "status.json" in p.read_text()}
    assert mentions <= {"exp_finish.py", "exp_gates.py", "experiment.py", "relay.sh"}, mentions
    gates = [l for l in (Path(STAGE) / "exp_gates.py").read_text().splitlines() if "status.json" in l]
    assert all(l.startswith("TOOL_FILES") or l.lstrip().startswith("# freeze.json and status.json") for l in gates), gates   # only the skip list names it
    src = (Path(STAGE) / "exp_finish.py").read_text()
    assert "open(" not in src and "json.load(" not in src and "read_text" not in src and "read_bytes" not in src


def sealed_world(exp, rows, bin):
    fill(exp, rows)
    return exp_finish.finish(exp, bin)


def test_analysis_refuses_unsealed(vw):
    exp, rows, bin = vw
    fill(exp, rows)
    with pytest.raises(ExperimentError, match="not sealed"):
        experiment_analyze.analyse(exp, bin)
    sealed_sha = exp_finish.finish(exp, bin)["records_sha256"]
    R = experiment_analyze.analyse(exp, bin)
    assert R["records_sha256"] == sealed_sha == exp_ledger.sealed_snapshot(exp)[1] and sealed_sha in experiment_analyze.md(R)
    assert (R["experiment"], R["verdict"], R["manifest_sha256"], R["arms"]) == (exp.id, "complete", exp.manifest_sha256, ["none", "ref"])
    exp_finish.unseal(exp, "test", bin)
    with pytest.raises(ExperimentError, match="not sealed"):
        experiment_analyze.analyse(exp, bin)


def test_analysis_refuses_what_is_not_complete_or_is_exploratory(new_exp, fake_bin):
    exp = new_exp("capped")
    exp_ledger.start(exp)
    rows = [dict(r, cost=0.5) for r in good_rows(exp)]
    bin = fake_bin({r["run_id"]: counts_for(r["idx"]) for r in rows})
    fill(exp, rows[:-1])
    assert exp_finish.finish(exp, bin)["state"] == "stopped_at_cap"
    with pytest.raises(ExperimentError, match="not complete"):
        experiment_analyze.analyse(exp, bin)
    done = new_exp("done")
    exp_ledger.start(done)
    r2 = good_rows(done)
    sealed_world(done, r2, fake_bin({r["run_id"]: counts_for(r["idx"]) for r in r2}))
    done.m["exploratory"] = True
    with pytest.raises(ExperimentError, match="exploratory"):
        experiment_analyze.analyse(done)
    done.m["exploratory"] = False
    done.m["plumbing"] = True
    with pytest.raises(ExperimentError, match="plumbing"):
        experiment_analyze.analyse(done)


def test_analysis_table_comes_from_ledger_rows_and_exclusions(vw):
    exp, rows, bin = vw
    rows = copy.deepcopy(rows)
    rows[3]["leak_hits"] = 1       # idx 4, arm none: excluded as a leak (and marked ok: verify says so, so mark it invalid instead)
    rows[3]["status"] = "INVALID_leak"
    sealed_world(exp, rows, bin)
    R = experiment_analyze.analyse(exp, bin)
    t = {(x["arm"], x["role"], x["chain"]): x for x in R["table"]}
    assert set(t) == {("none", "reader", None), ("ref", "writer", 1), ("ref", "reader", 1)}
    n = t[("none", "reader", None)]
    assert (n["runs"], n["steps"], n["ticks"], n["deaths"], n["episodes"]) == (1, 40, 2210, 2, 1)   # one kept row: idx 3
    assert n["deaths_per_1000_steps"] == 50.0 and abs(n["deaths_per_1000_ticks"] - 1000 * 2 / 2210) < 1e-12
    assert R["counts"]["none"]["reader"]["excluded"] == {"invalid": 1} and "- none reader: planned 2, present 2, kept 1" in experiment_analyze.md(R)


def test_a_validly_replaced_ok_row_is_excluded_not_kept(vw, fake_bin):
    """A try-2 writer replaces an `ok` first-try writer of a chain that wrote too few notes: the replaced row is excluded `replaced` (always), once, in the counts and in the analysis."""
    exp, rows, bin = vw
    rows = copy.deepcopy(rows)
    rows[0]["notes_written"] = 1                                   # idx 1: the chain's one first-try writer, ok, with a short notebook
    rep = dict(rows[0], idx=6, replaces=1, chain_try=2, run_id=run_id(6), notes_written=2)
    b = fake_bin({**{r["run_id"]: counts_for(r["idx"]) for r in rows}, rep["run_id"]: counts_for(1)})
    rep.update(counts_for(1))
    v = run_verify(exp, rows + [rep], b)
    assert [f for f in v.findings if f.severity == "blocking"] == [] and v.complete
    w = v.counts["ref"]["writer"]
    assert (w["planned"], w["present"], w["kept"], w["excluded"]) == (1, 2, 1, {"replaced": 1}), "the replaced row is not counted twice"
    assert exp_verify.replaced_idx(exp, rows + [rep]) == {1}
    assert exp_verify.excluded(rows[0], exp.m, {1}) == "replaced" and exp_verify.excluded(rows[0], exp.m) is None
    assert exp_verify.excluded(dict(rows[0], status="INVALID_adapter"), exp.m, {1}) == "invalid", "invalid is checked first"
    sealed_world(exp, rows + [rep], b)
    R = experiment_analyze.analyse(exp, b)
    t = {(x["arm"], x["role"], x["chain"]): x for x in R["table"]}
    assert t[("ref", "writer", 1)]["runs"] == 1 and t[("ref", "writer", 1)]["steps"] == 40, "the table counts the replacement, not both"
    assert R["counts"]["ref"]["writer"]["excluded"] == {"replaced": 1}
    # its ending and budget are flags while the replacement counts: a replaced row that did not spend its budget does not block
    soft = copy.deepcopy(rows)
    soft[0].update(steps=3, end_reason="turn_cap")
    cs = {r["run_id"]: dict(counts_for(r["idx"], steps=r["steps"]), end_reason=r["end_reason"]) for r in soft}
    cs[rep["run_id"]] = counts_for(1)
    v = run_verify(exp, soft + [rep], fake_bin(cs))
    assert v.complete and {f.severity for f in v.findings} == {"flag"}, [(f.check, f.severity) for f in v.findings]


def test_a_try_2_row_cannot_replace_a_first_try_row_of_a_chain_that_wrote_enough_notes(vw, fake_bin):
    exp, rows, bin = vw
    rows = copy.deepcopy(rows)
    rows[0]["notes_written"] = 2
    rep = dict(rows[0], idx=6, replaces=1, chain_try=2, run_id=run_id(6))
    b = fake_bin({**{r["run_id"]: counts_for(r["idx"]) for r in rows}, rep["run_id"]: counts_for(1)})
    rep.update(counts_for(1))
    v = run_verify(exp, rows + [rep], b)
    assert ("replacement", 6) in checks(v) and ("chain_try", 6) in checks(v) and not v.complete
    assert exp_verify.replaced_idx(exp, rows + [rep]) == set(), "no row is marked replaced by an invalid replacement"
    assert v.counts["ref"]["writer"]["kept"] == 2 and v.counts["ref"]["writer"]["excluded"] == {}


def test_a_row_with_a_replaces_that_is_planned_or_chained_wrongly_still_blocks(vw, fake_bin):
    exp, rows, bin = vw
    rows = copy.deepcopy(rows)
    assert ("replacement", 5) in checks(run_verify(exp, [dict(r, replaces=1) if r["idx"] == 5 else r for r in rows], bin)), "a planned row with `replaces` is blocking"
    twice = [dict(rows[0], idx=6, replaces=1, chain_try=1, run_id=run_id(6), status="INVALID_adapter"), dict(rows[0], idx=7, replaces=1, chain_try=1, run_id=run_id(7))]
    b = fake_bin({**{r["run_id"]: counts_for(r["idx"]) for r in rows}, run_id(6): counts_for(1), run_id(7): counts_for(1)})
    assert any(f.check == "replacement" and "replaced 2 times" in f.message for f in run_verify(exp, rows + [dict(t, **counts_for(1)) for t in twice], b).findings)


def test_transport_and_step_grain_are_one_per_experiment_and_the_surface_one_per_arm_and_role(vw, fake_bin):
    exp, rows, bin = vw
    for k, other in (("transport", "cli"), ("step_grain", "input")):
        for pick, what in ((lambda r: r["role"] == "writer", "between roles"), (lambda r: r["arm"] == "none", "between arms")):
            r2 = copy.deepcopy(rows)
            for r in r2:
                if pick(r):
                    r["step_grain" if k == "step_grain" else "transport"] = other
            cs = {r["run_id"]: dict(counts_for(r["idx"]), **{k: r[k]}) if pick(r) else counts_for(r["idx"]) for r in r2}
            v = run_verify(exp, r2, fake_bin(cs))
            assert [f.check for f in v.findings] == ["uniformity"] and k in v.findings[0].message and v.findings[0].severity == "blocking" and not v.complete, (k, what)


def test_a_writer_row_carries_the_players_model_whatever_the_writer_guard_says(vw):
    """`model` is the model the run's PLAYER used, for every role; `writer_model` guards note_model/note_cost (note_method), not the row's model."""
    exp, rows, bin = vw
    exp.m["guards"]["writer_model"] = "opus-writer"
    assert run_verify(exp, rows, bin).complete, "writer rows carry the player's model and verify"
    assert ("pins", 1) in checks(run_verify(exp, [dict(rows[0], model="opus-writer")] + rows[1:], bin)), "a writer row with the writer's model is not the player's"


def test_a_plumbing_experiments_rows_are_marked_and_it_is_never_exported(vw, fake_bin, new_exp):
    exp, rows, bin = vw
    assert not [f for f in run_verify(exp, rows, bin).findings if f.check == "plumbing"]
    exp.m["plumbing"] = True
    assert [f.idx for f in run_verify(exp, rows, bin).findings if f.check == "plumbing"] == [1, 2, 3, 4, 5], "a plumbing manifest's rows must say plumbing"
    assert not [f for f in run_verify(exp, [dict(r, plumbing=True) for r in rows], bin).findings if f.check == "plumbing"]
    exp.m["plumbing"] = False
    assert [f.idx for f in run_verify(exp, [dict(r, plumbing=True) for r in rows], bin).findings if f.check == "plumbing"] == [1, 2, 3, 4, 5]
    assert "plumbing" in exp_ledger.FIELDS and "plumbing" in exp_row.DERIVED
    exp.m["plumbing"] = True
    with pytest.raises(ExperimentError, match="plumbing"):
        exp_export.write_records(exp)


def test_the_layer_stamps_plumbing_on_the_rows_of_a_plumbing_manifest(new_exp, fake_bin):
    """Derived from the manifest like `exploratory`: a caller cannot pass it, and flipping `plumbing` after `start` is refused (the manifest sha is pinned)."""
    exp = new_exp("pl1")
    m = Path(exp.manifest_path)
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\nplumbing = true\n", 1))
    exp = experiment.load(m)
    exp_ledger.start(exp)
    bin = fake_bin({run_id(1): counts_for(1)})
    given = {"plan_idx": 1, "run_id": run_id(1), "status": "ok", "cost": 0.1, "model": "haiku"}
    row = exp_row.add_row(exp, dict(given), bin)
    assert row["plumbing"] is True and exp_ledger.rows(exp)[0]["plumbing"] is True
    with pytest.raises(ExperimentError, match="derived"):
        exp_row.add_row(exp, dict(given, idx=7, plumbing=False), bin)
    m.write_text(m.read_text().replace("plumbing = true\n", "", 1))   # the same manifest with the flag flipped is not the manifest the experiment started with
    with pytest.raises(ExperimentError):
        exp_ledger.start(experiment.load(m))


def test_the_launcher_passes_the_manifests_model_or_the_gate_refuses(exp, monkeypatch, tmp_path):
    """The gate refuses before anything is spent when the player profile cannot run `guards.model` the way the relay launches it."""
    assert exp_gates.launch_problems(exp) == []
    exp.m["guards"]["model"] = ""
    assert any("guards.model" in p for p in exp_gates.launch_problems(exp))
    exp.m["guards"]["model"] = "haiku"
    root = tmp_path / "bad-repo"
    (root / "players/claude-mcp").mkdir(parents=True)
    launcher = root / "players/claude-mcp/run-child.sh"
    launcher.write_text("#!/bin/sh\nexec claude -p \"$2\"\n")   # passes no model
    launcher.chmod(0o755)
    monkeypatch.setattr(exp_gates, "REPO_ROOT", str(root))
    got = exp_gates.launch_problems(exp)
    assert any("does not pass --model haiku for a player" in p for p in got) and any("a writer call" in p for p in got) and any("no GRUESIGHT_MODEL" in p for p in got), got
    launcher.write_text("#!/bin/sh\nexec claude -p \"$2\" --model wrong\n")
    assert any("does not pass --model haiku" in p for p in exp_gates.launch_problems(exp))
    launcher.unlink()
    assert any("missing" in p for p in exp_gates.launch_problems(exp))
    # an exploratory manifest is checked too (it spends money): the gate reports it
    exp.m["exploratory"] = True
    assert any("missing" in r for r in exp_gates.gate(exp, "unused-bin"))
    # a note-method arm with no writers would never run its method: refused for an exploratory manifest too (the relay would spend money on it)
    exp.m["arm"][0]["note_method"] = "reflection"
    exp.m["arm"][0]["chains"] = 0
    assert any("note_method reflection but no chains" in r for r in exp_gates.gate(exp, "unused-bin"))


def test_one_reader(vw, tmp_path):
    """Run `analyse` in a subprocess under an audit hook (hooks cannot be removed): it may open only the manifest and its directory (freeze.json is in it), run the pinned binary and the `post` tests' pytest subprocess, the arm
    configs (inside it), prereg_checks.py, python and this layer's own source, the experiment's rejected.jsonl (verify's one file), the workspace
    database inside snapshot, and $BIN. Then anything else raises: a run file, ledger.jsonl, another database, the database outside snapshot."""
    exp, rows, bin = vw
    sealed_world(exp, rows, bin)
    exp.close()
    ws = os.environ["GRUESIGHT_WORKSPACE"]
    other = tmp_path / "other.db"
    other.write_bytes(b"")
    (tmp_path / "ledger.jsonl").write_text("{}\n")
    (Path(exp.manifest_path).parent / "ledger.jsonl").write_text("{}\n")   # a decoy inside the manifest directory, which the hook allows
    script = tmp_path / "one_reader.py"
    script.write_text('''
import os, sqlite3, subprocess, sys
sys.path.insert(0, %(stage)r)
import experiment, exp_ledger, experiment_analyze, exp_runstore, tomllib, shlex   # everything it imports is loaded first
exp = experiment.load(%(manifest)r)
MDIR = os.path.dirname(os.path.realpath(%(manifest)r))
ROOTS = tuple(os.path.realpath(p) + os.sep for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, %(stage)r, os.path.dirname(os.__file__)))
DB = os.path.realpath(os.path.join(%(ws)r, "experiments.db"))
REJ = os.path.join(os.path.realpath(str(exp.dir)), "rejected.jsonl")
OPENED = []
BIN = %(bin)r
READERS = {"snapshot", "snapshot_state", "sealed_state", "sealed_snapshot", "sealed_export"}
def inside_snapshot():
    f = sys._getframe()
    while f:
        if f.f_code.co_name in READERS and f.f_code.co_filename.endswith("exp_ledger.py"):
            return True
        f = f.f_back
    return False
def hook(event, args):
    if event == "open":
        p = args[0]
        if isinstance(p, int):
            return
        p = os.path.realpath(os.fsdecode(p))
        OPENED.append(p)
        if p.startswith(ROOTS) or p == REJ or os.path.basename(p) == "prereg_checks.py" or p == MDIR or p.startswith(MDIR + os.sep):
            return
        raise RuntimeError("one reader: open %%s" %% p)
    if event == "sqlite3.connect":
        d = args[0].split("?")[0].replace("file:", "", 1)
        if os.path.realpath(d) == DB and inside_snapshot():
            return
        raise RuntimeError("one reader: sqlite3.connect %%s" %% args[0])
    if event in ("subprocess.Popen", "os.posix_spawn", "os.system", "os.exec", "os.spawn", "os.fork"):
        if event in ("subprocess.Popen", "os.posix_spawn") and str(args[0]) == BIN:
            return
        if event == "subprocess.Popen" and str(args[0]) == sys.executable and list(args[1][1:4]) == ["-P", "-m", "pytest"]:
            return   # verify runs the `post` tests (prereg_checks.py) in a pytest subprocess; it gets the rows on stdin and opens no database
        raise RuntimeError("one reader: %%s %%s" %% (event, args[:1]))
sys.addaudithook(hook)
R = experiment_analyze.analyse(exp)
assert R["records_sha256"] and R["table"], R
assert not [p for p in OPENED if os.path.basename(p) == "ledger.jsonl"], OPENED   # the decoy inside the manifest directory is never opened
def refused(f, *a):
    try:
        f(*a)
    except RuntimeError as e:
        assert "one reader" in str(e), e
        return True
    return False
assert refused(open, os.path.join(%(tmp)r, "ledger.jsonl"))
assert refused(open, os.path.join(%(tmp)r, "repo", "game", "gruesight.toml"))
assert refused(sqlite3.connect, %(other)r)
assert refused(sqlite3.connect, DB)   # the workspace database, but not through snapshot
assert refused(exp_ledger.rows, exp, True)
assert refused(subprocess.run, ["/usr/bin/true"])
print("ok", R["records_sha256"])
''' % {"stage": STAGE, "manifest": exp.manifest_path, "ws": ws, "bin": str(bin), "tmp": str(tmp_path), "other": str(other)})
    p = subprocess.run([sys.executable, "-I", str(script)], capture_output=True, text=True, env=dict(os.environ, GRUESIGHT_BIN=str(bin)))
    assert p.returncode == 0 and p.stdout.startswith("ok "), p.stdout + p.stderr
    # and the grep: no file but the legacy reader (exp_ledger.rows) and the finished experiments' own tools mentions the old ledger file
    from test_relay_lib import LEGACY_TOOLS
    assert "experiment_analyze.py" not in LEGACY_TOOLS
    mentions = {p.name for p in Path(STAGE).iterdir() if p.is_file() and not p.name.startswith("test_") and p.name != "conftest.py" and "ledger.jsonl" in p.read_text(errors="replace")}
    assert mentions - {"exp_ledger.py"} == set(LEGACY_TOOLS)


# ---- claim tags, the freeze (G1) and the start gate (G2) ----
import hashlib, shutil, sqlite3
from types import SimpleNamespace

import exp_gates, exp_prereg, exp_row, exp_runstore
from conftest import CHECKS, CK_ID, PREREG, SCHEMA, write_valid_records


@pytest.fixture
def fz(new_exp, fake_bin, monkeypatch, tmp_path, fast_rehearsal, memo_pytest):
    """A repository-shaped world for the freeze: the experiment's directory is a git work tree (in tmp) with a pinned scripts/stage_c, schema, a
    note-method declaration naming a file, and a binary that answers schema-sha and the checkpoint's run-counts. `fz.commit()` commits everything."""
    exp = new_exp("fz")
    root = Path(os.path.realpath(Path(exp.manifest_path).parents[1]))
    Path(exp_ledger.freeze_path(exp)).unlink()
    for rel, text in {"scripts/stage_c/a.py": "x = 1\n", "note-methods/m.toml": 'id = "m"\nfiles = ["players/claude/p.txt"]\n', "players/claude/p.txt": "prompt\n",
                      }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    (root / "players/claude-mcp").mkdir(parents=True, exist_ok=True)   # the real launcher: the gate runs it with a fake claude to see that it passes --model (exp_gates.launch_problems)
    shutil.copy(Path(__file__).resolve().parents[2] / "players/claude-mcp/run-child.sh", root / "players/claude-mcp/run-child.sh")
    (root / "schema").mkdir()
    shutil.copy(SCHEMA, root / "schema" / "experiments.sql")
    monkeypatch.setattr(exp_gates, "REPO_ROOT", str(root))
    git = lambda *a: subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "-C", str(root), *a],
                                    check=True, capture_output=True)
    git("init", "-q")
    ns = SimpleNamespace(exp=exp, root=root, bin=fake_bin({CK_ID: counts_for(0)}))
    ns.commit = lambda: (git("add", "-A"), git("commit", "-q", "--allow-empty", "-m", "x"))
    ns.records = lambda **kw: write_valid_records(exp, fake_bin, tmp_path / "plumb-world", **kw)
    ns.write = lambda rel, text: (root / rel).parent.mkdir(parents=True, exist_ok=True) or (root / rel).write_text(text)
    write_valid_records(exp, fake_bin, tmp_path / "plumb-world")   # a real rehearsal and plumbing record, committed with the rest
    ns.commit()
    ns.freeze = lambda: (exp_gates.freeze(exp, ns.bin), ns.commit())[0]
    ns.gate = lambda: exp_gates.gate(exp, ns.bin)
    return ns


def test_freeze_writes_a_record_the_gate_accepts(fz):
    record, sha = fz.freeze()
    path = Path(exp_ledger.freeze_path(fz.exp))
    assert path.parent == fz.root / "st" and exp_ledger.freeze_sha(fz.exp) == sha and json.loads(path.read_text()) == record
    assert str(fz.root) not in path.read_text(), "no absolute path in the record"
    assert (record["claims"], record["plan_sha256"], record["prereg"]) == ({"plan-built": ["post", "pre"]}, exp_ledger.plan_sha256(fz.exp.plan_rows()), "st/prereg.md")
    assert {"repo:scripts/stage_c/a.py", "repo:note-methods/m.toml", "repo:players/claude/p.txt", "repo:players/claude-mcp/run-child.sh", "repo:schema/experiments.sql", "repo:st/fz.toml",
            "repo:st/prereg.md", "repo:st/prereg_checks.py", "repo:st/rehearsal.json", "repo:st/plumbing.json", "repo:st/base-rate.json", "repo:st/arms/read.toml", "repo:st/arms/learn.toml", "experiment:bin/gruesight", "binary-schema-sha",
            "checkpoint:L"} == set(record["pins"])
    assert record["pins"]["checkpoint:L"] == {"what": "checkpoint", "root": "run", "path": CK_ID, "sha256": "%064x" % 0}
    assert fz.gate() == []
    exp_ledger.start(fz.exp)
    assert fz.gate() == [] and fz.exp.read_conn.execute("SELECT freeze_sha FROM experiments WHERE id=?", (fz.exp.id,)).fetchone()[0] == sha
    with pytest.raises(ExperimentError, match="new experiment name"):
        fz.freeze()


def test_editing_the_player_table_after_the_freeze_is_refused_by_the_gate(fz):
    """The player keys are in no plan row, but every plan row carries the manifest's sha and the manifest is pinned: a [player] edit is refused twice over."""
    fz.freeze()
    assert fz.gate() == []
    m = Path(fz.exp.manifest_path)
    m.write_text(m.read_text().replace("[guards]", '[player]\nmodel = "haiku"\n[guards]', 1))
    edited = experiment.load(m)
    got = exp_gates.gate(edited, fz.bin)
    assert any("pin repo:st/fz.toml changed" in r for r in got) and any("the plan differs from the freeze" in r for r in got), got


def test_untagged_claim_fails_freeze(fz):
    fz.write("st/prereg.md", PREREG.replace("## A,", "- Seeds are fixed.\n\n## A,"))
    fz.commit()
    with pytest.raises(ExperimentError, match="untagged item: '- Seeds are fixed.'"):
        fz.freeze()
    assert not Path(exp_ledger.freeze_path(fz.exp)).exists()


@pytest.mark.parametrize("prereg, checks, message", [
    (PREREG.replace("{C:plan-built}", "{C:plan-built} {C:seeds}", 1), CHECKS, "claim seeds has no check"),
    (PREREG, CHECKS + '\n\n@pytest.mark.claim("extra")\n@pytest.mark.pre\ndef test_extra(ctx):\n    pass\n', "check for claim extra has no tag"),
    (PREREG, CHECKS + "\n\ndef test_loose(ctx):\n    pass\n", "test prereg_checks.py::test_loose has no claim marker"),
    (PREREG, CHECKS + '\n\n@pytest.mark.claim("plan-built")\ndef test_phaseless(ctx):\n    pass\n', "has neither a `pre` nor a `post` marker"),
    (PREREG.replace("## D, Data strategy", "## Data"), CHECKS, "no D section"),
    (PREREG.replace("- The plan is built from the manifest. {C:plan-built}", "Some prose. {C:plan-built}"), CHECKS, "neither a bullet nor a table row"),
])
def test_freeze_needs_every_claim_tagged_and_checked(fz, prereg, checks, message):
    fz.write("st/prereg.md", prereg)
    fz.write("st/prereg_checks.py", checks)
    fz.commit()
    with pytest.raises(ExperimentError, match=message):
        fz.freeze()


def test_prereg_parse():
    ids, manual, problems = exp_prereg.parse(PREREG + "\n## Notes\n\nfree text is fine outside D and A\n")
    assert (ids, manual, problems) == (["plan-built"], [], [])
    t = ("## D, Data\n\n- one {C:a}\n  continued {C:b}\n- two {C:manual: owner, before unblinding: labels 20 notes}\n\n| h | v |\n|---|---|\n| row | {C:c} |\n| bare |\n\n"
         "### sub\n\n- {C:d}\n\n## A. Answer\n\n1. {C:e}\n")
    ids, manual, problems = exp_prereg.parse(t)
    assert ids == ["a", "b", "c", "d", "e"] and manual == ["owner, before unblinding: labels 20 notes"] and problems == ["section D: untagged item: '| bare |'"]
    assert exp_prereg.parse("## D, x\n\n- {C:manual: }\n- {C:bad id}\n\n## A, y\n")[2] == ["section D: a manual tag must read `manual: <who>, <when>: <reason>`: '- {C:manual: }'", "section D: 'bad id' is not a claim id"]


def test_failing_check_blocks(fz):
    """A `pre` test that fails, errors, or is not collected blocks the freeze and the gate alike (pytest exit 5 is a failure)."""
    fz.write("st/prereg_checks.py", CHECKS.replace("assert ctx.plan and", "assert not ctx.plan and"))
    fz.commit()
    with pytest.raises(ExperimentError, match="`pre` tests did not pass"):
        fz.freeze()
    fz.write("st/prereg_checks.py", CHECKS.replace("def test_plan_is_built(ctx):", "def test_plan_is_built(ctx, nope):"))
    fz.commit()
    with pytest.raises(ExperimentError, match="`pre` tests did not pass"):
        fz.freeze()
    fz.write("st/prereg_checks.py", CHECKS)
    fz.commit()
    fz.freeze()
    assert fz.gate() == []
    for broken, frag in ((CHECKS.replace("assert ctx.plan and", "assert not ctx.plan and"), "`pre` tests did not pass (pytest exit 1)"),
                         (CHECKS.replace("@pytest.mark.pre\n", ""), "pytest exit 5, no tests collected")):
        fz.write("st/prereg_checks.py", broken)
        reasons = fz.gate()
        assert any(frag in r for r in reasons), reasons
        assert any("pin repo:st/prereg_checks.py changed" in r for r in reasons)
    fz.write("st/prereg_checks.py", CHECKS)
    assert fz.gate() == []


def test_gate_refuses_changed_claims(fz):
    fz.freeze()
    fz.write("st/prereg_checks.py", CHECKS + '\n\n@pytest.mark.claim("extra")\n@pytest.mark.pre\ndef test_extra(ctx):\n    pass\n')
    assert any("collected claims differ" in r and "extra" in r for r in fz.gate())
    fz.write("st/prereg_checks.py", CHECKS.replace("@pytest.mark.post", "@pytest.mark.pre"))
    assert any("collected claims differ" in r and '"plan-built": ["pre"]' in r for r in fz.gate())


def test_gate_refuses_changed_pin(fz):
    fz.freeze()
    fz.write("scripts/stage_c/a.py", "x = 2\n")
    assert fz.gate() == ["pin repo:scripts/stage_c/a.py changed (frozen %s, now %s)" % (
        hashlib.sha256(b"x = 1\n").hexdigest()[:12], hashlib.sha256(b"x = 2\n").hexdigest()[:12])]
    fz.write("scripts/stage_c/a.py", "x = 1\n")
    assert fz.gate() == []
    for rel, new in (("st/arms/read.toml", 'preset = "other"\n'), ("st/fz.toml", None), ("players/claude/p.txt", "other\n")):
        old = (fz.root / rel).read_text()
        fz.write(rel, new if new is not None else old + "\n-- changed\n")
        assert any(r.startswith("pin repo:%s changed" % rel) for r in fz.gate()), rel
        fz.write(rel, old)
    assert fz.gate() == []
    fz.write("schema/experiments.sql", (fz.root / "schema/experiments.sql").read_text() + "\n-- changed\n")
    assert any("pin repo:schema/experiments.sql changed" in r for r in fz.gate())
    fz.write("schema/experiments.sql", SCHEMA.read_text())
    assert fz.gate() == []
    # the checkpoint's run and the binary
    shutil.copy(fz.bin, fz.bin.parent / "other")
    (fz.bin.parent / "other").write_text((fz.bin.parent / "other").read_text() + "# changed\n")
    reasons = exp_gates.gate(fz.exp, fz.bin.parent / "other")
    assert [r for r in reasons if r.startswith("pin ")] == ["pin experiment:bin/gruesight changed (frozen %s, now %s)" % (
        exp_gates._sha(fz.bin)[:12], exp_gates._sha(fz.bin.parent / "other")[:12])]
    (fz.bin.parent / ("%s.json" % CK_ID)).write_text(json.dumps(dict(counts_for(0), run_sha256="%064x" % 9)))
    assert any(r.startswith("pin checkpoint:L changed") for r in fz.gate())


def test_gate_pins_the_experiments_own_binary(fz):
    """Once the relay has copied the binary into the experiment, that copy is what is pinned; another binary with other bytes is refused."""
    pinned = Path(exp_runstore.pinned_bin(fz.exp))
    pinned.parent.mkdir(parents=True)
    shutil.copy(fz.bin, pinned)
    record, _ = fz.freeze()
    assert record["pins"]["experiment:bin/gruesight"]["sha256"] == exp_gates._sha(pinned) and fz.gate() == []
    other = fz.bin.parent / "other"
    other.write_text(fz.bin.read_text() + "# other\n")
    assert any("not the experiment's pinned binary" in r for r in exp_gates.gate(fz.exp, other))
    pinned.write_text(pinned.read_text() + "# edited\n")
    assert any(r.startswith("pin experiment:bin/gruesight changed") for r in exp_gates.gate(fz.exp, pinned))


def test_gate_refuses_a_binary_whose_schema_is_not_the_files(fz):
    fz.freeze()
    fz.bin.write_text(fz.bin.read_text().replace("echo ", "echo 1"))
    reasons = fz.gate()
    assert any("schema-sha" in r for r in reasons), reasons
    fz.bin.write_text("#!/bin/sh\nexit 3\n")
    assert any("schema-sha exited 3" in r for r in fz.gate())
    with pytest.raises(ExperimentError, match="schema-sha exited 3"):
        exp_gates.pin_set(fz.exp, fz.bin)


@pytest.mark.parametrize("rel", ["scripts/stage_c/new.py", "scripts/stage_c/sub/deep.sh", "note-methods/new.py", "probes/p.toml", "players/claude-mcp/new.json", "schema/new.sql"])
def test_pin_set_covers_tree(fz, rel):
    """A new file under a pinned directory (one that does not exist yet, `probes/`, included) is not in the recorded pin set, so the gate refuses
    and names it. Removal and change refuse the same way; `__pycache__` is not part of the tree."""
    fz.freeze()
    fz.write(rel, "# new\n" if not rel.endswith(".toml") else 'id = "p"\n')
    assert fz.gate() == ["pin repo:%s is not in the freeze record (a new file under a pinned directory, or a new input)" % rel]
    (fz.root / rel).unlink()
    fz.write("scripts/stage_c/__pycache__/a.cpython-315.pyc", "junk")
    assert fz.gate() == []
    (fz.root / "scripts/stage_c/a.py").unlink()
    assert fz.gate() == ["pin repo:scripts/stage_c/a.py is in the freeze record and gone now"]


def test_declaration_files_join_the_pin_set(fz):
    fz.write("note-methods/m.toml", 'id = "m"\nafter_run = ["python3", "note-methods/run.py", "--flag"]\nfiles = ["players/claude/p.txt"]\n')
    fz.write("note-methods/run.py", "pass\n")
    fz.commit()
    record, _ = fz.freeze()
    assert record["pins"]["repo:players/claude/p.txt"]["what"] == "declared-file"
    assert "repo:note-methods/run.py" in record["pins"]
    fz.write("players/claude/p.txt", "changed\n")
    assert any(r.startswith("pin repo:players/claude/p.txt changed") for r in fz.gate())
    fz.write("players/claude/p.txt", "prompt\n")
    (fz.root / "players/claude/p.txt").unlink()
    reasons = fz.gate()
    assert any("note-methods/m.toml names players/claude/p.txt, which does not exist" in r for r in reasons), reasons
    with pytest.raises(ExperimentError, match="which does not exist"):
        exp_gates.pin_set(fz.exp, fz.bin)


def test_freeze_refuses_files_git_does_not_hold(fz):
    fz.write("scripts/stage_c/a.py", "x = 3\n")
    fz.records()   # records for the changed code, so the only refusal left is git's
    with pytest.raises(ExperimentError, match="scripts/stage_c/a.py has uncommitted changes"):
        fz.freeze()
    fz.commit()
    fz.write("scripts/stage_c/b.py", "y = 1\n")
    fz.records()
    with pytest.raises(ExperimentError, match="scripts/stage_c/b.py is not committed"):
        fz.freeze()


def test_gate_refuses_changed_freeze_record(fz):
    record, sha = exp_gates.freeze(fz.exp, fz.bin)   # not committed yet
    assert any("freeze.json is not committed" in r for r in fz.gate())
    fz.commit()
    assert fz.gate() == []
    exp_ledger.start(fz.exp)
    path = Path(exp_ledger.freeze_path(fz.exp))
    path.write_text(path.read_text().replace('"format":1', '"format":1,"note":"edited"'))
    assert any("freeze.json has uncommitted changes" in r for r in fz.gate())
    fz.commit()   # committed, but not the freeze the experiment started under
    reasons = fz.gate()
    assert len(reasons) == 1 and "started under %s" % sha in reasons[0], reasons
    with pytest.raises(ExperimentError, match="new experiment name"):
        exp_ledger.start(fz.exp)


def test_gate_fails_closed(fz):
    assert any("freeze record" in r for r in fz.gate())   # no freeze.json yet
    fz.freeze()
    assert fz.gate() == []
    assert any("cannot read" in r for r in exp_gates.gate(fz.exp, fz.bin.parent / "nope"))
    shutil.move(fz.root / ".git", fz.root.parent / "git-moved")   # git cannot answer: the record's commit state is unknown
    assert any("git ls-files failed" in r for r in fz.gate())
    shutil.move(fz.root.parent / "git-moved", fz.root / ".git")
    Path(exp_ledger.freeze_path(fz.exp)).write_text("{")
    assert any("cannot be read" in r for r in fz.gate())
    fz.write("st/freeze.json", json.dumps({"format": 1}))
    assert any("not a format-1 record" in r for r in fz.gate())


def test_gate_refuses_sealed_experiment(fz, fake_bin):
    fz.freeze()
    exp = fz.exp
    exp_ledger.start(exp)
    rows = good_rows(exp)
    fz.bin = fake_bin({**{r["run_id"]: counts_for(r["idx"]) for r in rows}, CK_ID: counts_for(0)})
    assert fz.gate() == []
    fill(exp, rows)
    assert exp_finish.finish(exp, fz.bin)["state"] == "complete"
    reasons = fz.gate()
    assert len(reasons) == 1 and "is sealed" in reasons[0], reasons
    exp_finish.unseal(exp, "raise the cap", fz.bin)
    assert fz.gate() == []
    exp_finish.finish(exp, fz.bin)
    assert any("is sealed" in r for r in fz.gate())
    p = cli(exp, fz.bin, "gate")   # the CLI: every reason on its own line, exit 6
    assert p.returncode == 6 and p.stderr.startswith("gate: ") and all(l.startswith("gate: ") for l in p.stderr.splitlines()), p.stderr


def exploratory_exp(new_exp, tmp_path):
    m = make_world(tmp_path / "ex", "ex", "ex.toml")
    m.write_text(m.read_text().replace('prereg = "prereg.md"\n', "exploratory = true\n"))
    (m.parent / "prereg.md").unlink()
    (m.parent / "prereg_checks.py").unlink()
    return experiment.load(m)


def test_exploratory_runs_but_never_analyses(workspace, tmp_path, clock, fake_bin):
    """No freeze record, no checks: the gate lets it run (still refusing a sealed one), the row insert marks every row exploratory, a caller
    cannot set that or the freeze, verify passes, and `analyse` refuses."""
    exp = exploratory_exp(None, tmp_path)
    try:
        assert exp_gates.gate(exp, "/nonexistent") == [] and exp_ledger.freeze_sha(exp) is None
        with pytest.raises(ExperimentError, match="exploratory: it is never frozen"):
            exp_gates.freeze(exp, "/nonexistent")
        exp_ledger.start(exp)
        assert exp.read_conn.execute("SELECT freeze_sha FROM experiments").fetchone() == (None,)
        plan = exp.plan_rows()
        bin = fake_bin({run_id(p["idx"]): counts_for(p["idx"]) for p in plan})
        for p in plan:
            given = {"plan_idx": p["idx"], "status": "ok", "run_id": run_id(p["idx"]), "model": "haiku", "cost": 0.1, "binary_sha256": HEX, "launcher_sha256": HEX, "surface_sha256": HEX}
            for bad in ({"exploratory": False}, {"freeze_sha": HEX}):
                with pytest.raises(ExperimentError, match="derived"):
                    exp_row.build_row(exp, dict(given, **bad), bin)
            assert exp_row.add_row(exp, given, bin)["exploratory"] is True
        assert all(r["exploratory"] is True for r in exp_ledger.rows(exp))
        s = exp_finish.finish(exp, bin)
        assert (s["state"], s["sealed"], s["freeze_sha"]) == ("complete", True, None), s["verify"]
        with pytest.raises(ExperimentError, match="exploratory"):
            experiment_analyze.analyse(exp, bin)
        assert "is sealed" in exp_gates.gate(exp, bin)[0]
        # a row that does not say so is a finding
        rows = [dict(r) for r in exp_ledger.rows(exp)]
        rows[0].pop("exploratory")
        v = exp_verify.verify(exp, vstate(exp, rows), bin)
        assert [(f.check, f.idx) for f in v.findings] == [("freeze", 1)]
        p = cli(exp, bin, "gate")
        assert p.returncode == 6 and "is sealed" in p.stderr
    finally:
        exp.close()


def test_frozen_rows_carry_the_freeze_not_exploratory(vw):
    exp, rows, bin = vw
    given = {"plan_idx": 1, "status": "ok", "run_id": rows[0]["run_id"], "model": "haiku", "cost": 0.1}
    r = exp_row.build_row(exp, given, bin)
    assert r["freeze_sha"] == exp_ledger.freeze_sha(exp) and "exploratory" not in r


def test_verify_checks_the_freeze(vw, real_checks):
    exp, rows, bin = vw
    assert run_verify(exp, rows, bin).complete
    bad = copy.deepcopy(rows)
    bad[1]["freeze_sha"] = HEX
    bad[2]["exploratory"] = True
    assert checks(run_verify(exp, bad, bin)) == [("freeze", 2), ("freeze", 3)]
    path = Path(exp_ledger.freeze_path(exp))
    good = path.read_text()
    path.write_text(good.replace('"pins":{}', '"pins":{},"x":1'))   # the record is not the one the experiment started under
    v = run_verify(exp, rows, bin)
    assert [f.check for f in v.findings] == ["freeze"] and "started under" in v.findings[0].message
    # the plan rebuilt now is not the frozen plan: the experiment row's freeze_sha follows the file, so only the plan check can say it
    other = good.replace(exp_ledger.plan_sha256(exp.plan_rows()), HEX)
    path.write_text(other)
    osha = hashlib.sha256(other.encode()).hexdigest()
    state = ([dict(r, freeze_sha=osha) for r in rows], "0" * 64, [], dict(exp_ledger.snapshot_state(exp)[3], freeze_sha=osha))
    v = exp_verify.verify(exp, state, bin)
    assert [(f.check, f.message) for f in v.findings] == [("freeze", "the plan rebuilt now is not the plan the freeze pinned")]
    path.unlink()
    assert [f.check for f in run_verify(exp, rows, bin).findings] == ["freeze"]
    path.write_text(good)
    assert run_verify(exp, rows, bin).complete
    Path(exp.manifest_path).with_name("prereg_checks.py").write_text(CHECKS.replace("assert ctx.rows is not None", "assert False, 'post claim broken'"))
    v = run_verify(exp, rows, bin)
    assert [f.check for f in v.findings] == ["post"] and "`post` tests did not pass (pytest exit 1)" in v.findings[0].message and not v.complete
    Path(exp.manifest_path).with_name("prereg_checks.py").write_text(CHECKS.replace("@pytest.mark.post", ""))
    v = run_verify(exp, rows, bin)
    assert [f.check for f in v.findings] == ["post"] and "no tests collected" in v.findings[0].message


def test_start_refuses_a_missing_or_changed_freeze(new_exp):
    exp = new_exp("st1")
    path = Path(exp_ledger.freeze_path(exp))
    good = path.read_text()
    path.unlink()
    with pytest.raises(ExperimentError, match="no freeze record"):
        exp_ledger.start(exp)
    path.write_text(good)
    exp_ledger.start(exp)
    exp_ledger.start(exp)
    path.write_text(good.replace('"pins":{}', '"pins":{},"x":1'))
    with pytest.raises(ExperimentError, match="new experiment name"):
        exp_ledger.start(exp)


# ---- the claim checks that must not pass by accident ----
SKIPPED = CHECKS.replace('@pytest.mark.pre\ndef test_plan_is_built(ctx):\n', '@pytest.mark.pre\ndef test_plan_is_built(ctx):\n    pytest.skip("cannot run here")\n')
XFAIL = CHECKS.replace("@pytest.mark.pre\n", "@pytest.mark.pre\n@pytest.mark.xfail\n").replace("assert ctx.plan and", "assert not ctx.plan and")
SKIPPED_POST = CHECKS.replace("    assert ctx.rows is not None", '    pytest.importorskip("no_such_module_for_the_check")')
ERRORING_POST = CHECKS.replace("    assert ctx.rows is not None", "    raise RuntimeError('boom')")


@pytest.mark.parametrize("checks_text, outcome", [(SKIPPED, "skipped"), (XFAIL, "xfailed")])
def test_a_skipped_or_xfailed_pre_check_blocks_freeze_and_gate(fz, checks_text, outcome):
    fz.write("st/prereg_checks.py", checks_text)
    fz.commit()
    with pytest.raises(ExperimentError, match=r"exp-not-passed: prereg_checks.py::test_plan_is_built \(%s\)" % outcome):
        fz.freeze()
    fz.write("st/prereg_checks.py", CHECKS)
    fz.commit()
    fz.freeze()
    fz.write("st/prereg_checks.py", checks_text)
    assert any("test_plan_is_built (%s)" % outcome in r for r in fz.gate())


@pytest.mark.parametrize("text, frag", [(SKIPPED_POST, "test_ledger_rows_are_given (skipped)"), (ERRORING_POST, "pytest exit 1")])
def test_a_skipped_or_erroring_post_check_blocks_verify(vw, real_checks, text, frag):
    exp, rows, bin = vw
    Path(exp.manifest_path).with_name("prereg_checks.py").write_text(text)
    v = run_verify(exp, rows, bin)
    assert [f.check for f in v.findings] == ["post"] and frag in v.findings[0].message and not v.complete


@pytest.mark.parametrize("text", ["def test_x(:\n", "import no_such_module_at_all\n"])
def test_unimportable_checks_are_a_refusal_not_zero_claims(fz, text):
    fz.write("st/prereg_checks.py", text)
    fz.commit()
    with pytest.raises(ExperimentError, match="no tests could be collected|did not pass"):
        fz.freeze()
    fz.write("st/prereg_checks.py", CHECKS)
    fz.commit()
    fz.freeze()
    fz.write("st/prereg_checks.py", text)
    reasons = fz.gate()
    assert any("no tests could be collected" in r or "did not pass" in r for r in reasons), reasons


def test_a_lone_pipe_line_is_an_untagged_item():
    ids, _, problems = exp_prereg.parse("## D, x\n\n| The effect is large |\n\n## A, y\n\n| h | v |\n|---|---|\n| r {C:a} | 1 |\n")
    assert problems == ["section D: untagged item: '| The effect is large |'"] and ids == ["a"]


def test_manual_tags_name_who_when_and_why():
    for body, ok in (("owner, before unblinding: labels 20 notes", True), ("owner: labels notes", False), ("owner before unblinding labels", False), ("owner, later:", False)):
        assert (exp_prereg.parse("## D, x\n\n- {C:manual: %s}\n\n## A, y\n" % body)[2] == []) is ok, body


def test_checkpoint_run_id_comes_from_run_id_file(fz):
    ck = fz.root / "game" / "runs" / "ck"
    record, _ = fz.freeze()
    assert record["pins"]["checkpoint:L"]["path"] == CK_ID
    (ck / "run.id").unlink()
    assert any("no run.id" in r and "gruesight import" in r for r in fz.gate())
    (ck / "run.id").write_text("not-an-id\n")
    assert any("run.id is not one line of 32 hex" in r for r in fz.gate())
    (ck / "run.id").write_text(CK_ID + "\n")
    (fz.bin.parent / ("%s.json" % CK_ID)).unlink()   # run-counts fails for the checkpoint
    assert any("run-counts" in r for r in fz.gate())
    assert exp_runstore.checkpoint_run_id(str(ck)) == CK_ID


def test_pin_set_refuses_what_it_cannot_pin(fz):
    fz.freeze()
    (fz.root / "stray").mkdir()
    (fz.root / "scripts/stage_c/linkdir").symlink_to(fz.root / "stray")
    assert any("symlinked directory" in r for r in fz.gate())
    (fz.root / "scripts/stage_c/linkdir").unlink()
    fz.write("scripts/stage_c/old.pyc", "x")
    assert any("byte-code outside __pycache__" in r for r in fz.gate())
    (fz.root / "scripts/stage_c/old.pyc").unlink()
    (fz.root.parent / "outside.txt").write_text("o")
    (fz.root / "scripts/stage_c/out.txt").symlink_to(fz.root.parent / "outside.txt")
    assert any("pointing outside the repository" in r for r in fz.gate())
    (fz.root / "scripts/stage_c/out.txt").unlink()
    (fz.root / "scripts/stage_c/ln.py").symlink_to(fz.root / "scripts/stage_c/a.py")   # inside the repo: keyed by its own path, with the target's bytes
    reasons = fz.gate()
    assert reasons == ["pin repo:scripts/stage_c/ln.py is not in the freeze record (a new file under a pinned directory, or a new input)"], reasons
    (fz.root / "scripts/stage_c/ln.py").unlink()
    fz.write("st/conftest.py", "# helper\n")   # every .py beside the manifest is pinned
    assert any(r.startswith("pin repo:st/conftest.py is not in") for r in fz.gate())
    fz.write("st/conftest.py", "# helper\n")
    (fz.root / "st/conftest.py").unlink()
    assert fz.gate() == []


def test_freeze_records_python_and_sqlite(fz):
    record, _ = fz.freeze()
    assert record["python"] == sys.version.split()[0] and record["sqlite"] == sqlite3.sqlite_version


def test_start_validates_the_freeze_record_it_hashes(new_exp):
    exp = new_exp("sv")
    path = Path(exp_ledger.freeze_path(exp))
    for text in ("not json", "[]", json.dumps({"format": 2, "experiment": exp.id}), json.dumps({"format": 1, "experiment": "game/other"})):
        path.write_text(text)
        with pytest.raises(ExperimentError, match="not a format-1 freeze record of experiment game/sv"):
            exp_ledger.start(exp)


def test_a_frozen_experiment_is_not_restarted_as_exploratory_nor_the_reverse(new_exp, tmp_path):
    exp = new_exp("fx")
    exp_ledger.start(exp)
    m = Path(exp.manifest_path)
    m.write_text(m.read_text().replace('prereg = "prereg.md"\n', 'prereg = "prereg.md"\nexploratory = true\n'))
    with pytest.raises(ExperimentError, match="started under freeze|started with manifest"):
        exp_ledger.start(experiment.load(m))
    ex = exploratory_exp(None, tmp_path)
    try:
        exp_ledger.start(ex)
        m2 = Path(ex.manifest_path)
        m2.write_text(m2.read_text().replace("exploratory = true\n", 'prereg = "prereg.md"\n'))
        (m2.parent / "prereg.md").write_text(PREREG)
        e2 = experiment.load(m2)
        cheap = __import__("conftest").cheap_freeze
        cheap(e2)
        with pytest.raises(ExperimentError, match="started under freeze|started with manifest"):
            exp_ledger.start(e2)
    finally:
        ex.close()


def test_tool_files_are_skipped_only_in_the_manifest_directory(fz):
    fz.write("scripts/stage_c/freeze.json", "{}\n")   # a file of that name anywhere else in a pinned tree is code like any other
    pins = exp_gates.pin_set(fz.exp, fz.bin)
    assert "repo:scripts/stage_c/freeze.json" in pins and "repo:st/freeze.json" not in pins and "repo:st/rehearsal.json" in pins


def test_a_symlinked_python_file_beside_the_manifest_that_leaves_the_repository_is_refused(fz, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n")
    (fz.root / "st" / "helper.py").symlink_to(outside)
    with pytest.raises(ExperimentError, match="symlink pointing outside the repository"):
        exp_gates.pin_set(fz.exp, fz.bin)
