"""Test-only fixtures for the experiment layer: a workspace database built from schema/workspace.sql (Rust creates the real one),
run rows the fixture inserts into the run store, a tiny experiment on disk, fixed clock and commit, and the layer authorizer (D16)."""
import hashlib, json, os, sqlite3, stat, sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exp_db, exp_finish, exp_gates, exp_ledger, exp_rehearsal, experiment

SCHEMA = Path(__file__).resolve().parents[2] / "schema" / "experiments.sql"
LAYER_TABLES = {"experiments", "experiment_runs", "seal_events"}


def make_db(directory, app=exp_db.APPLICATION_ID, version=exp_db.SCHEMA_VERSION, wal=True):
    """Build `<directory>/experiments.db` from `schema/experiments.sql`."""
    Path(directory).mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(Path(directory) / exp_db.DB_FILE, isolation_level=None)
    if wal:
        assert c.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    c.executescript(SCHEMA.read_text())
    c.execute("PRAGMA application_id=%d" % app)
    c.execute("PRAGMA user_version=%d" % version)
    c.close()


def add_runs(directory, *run_ids):
    """Compatibility no-op: core `runs` live in `gruesight.db`, not `experiments.db`."""
    return None


CK_ID = "%032x" % 0xc0   # the checkpoint run's id, in its run.id file


def run_id(n):
    return "%032x" % n


PREREG = """# t1 prereg

## D, Data strategy

- The plan is built from the manifest. {C:plan-built}

## A, Answer strategy

| item | value |
|---|---|
| ledger rows exist at the ledger check | {C:plan-built} |
"""
CHECKS = """import pytest


@pytest.mark.claim("plan-built")
@pytest.mark.pre
def test_plan_is_built(ctx):
    assert ctx.plan and ctx.plan == ctx.experiment.build(ctx.exp)


@pytest.mark.claim("plan-built")
@pytest.mark.post
def test_ledger_rows_are_given(ctx):
    assert ctx.rows is not None


def _d(rows):
    kept = [r for r in rows if r["status"] == "ok" and r["role"] == "reader" and r["steps"]]
    rate = lambda arm: sum(r["deaths"] for r in kept if r["arm"] == arm) / max(sum(r["steps"] for r in kept if r["arm"] == arm), 1)
    return rate("ref") - rate("none")


def rehearsal_decide(rows, manifest, rng):
    if len(rows) < sum(a["readers"] + a["chains"] * a["writers_per_chain"] for a in manifest["arm"]):
        return {"incomplete": True}
    d = _d(rows)
    return {"reject": abs(d) > 0.03, "positive": d < -0.03}


def _always(rows, manifest, rng):
    return {"reject": True, "positive": True}


rehearsal_broken = {"always_reject": _always}
"""


BASE_RATE = json.dumps({"runs": [{"steps": 40, "ticks": 2000 + 10 * i, "deaths": i % 2, "episodes": 1 + i % 2, "end_reason": "step_budget"} for i in range(10)]})
REHEARSAL = """[rehearsal]
base_rate = "base-rate.json"
base_rate_sha256 = "%s"
seed = 11
deaths_per_step = 0.1
chain_sd = 0.3
overdispersion = 0.2
zero_step_rate = 0.05
invalid_rate = 0.03
leak_rate = 0.02
step_spread = 0.2
note_fail_rate = 0.1
effect = { ref = 0.1 }
"""


_PYTEST_RUNS = {}


@pytest.fixture
def memo_pytest(monkeypatch):
    """The freeze world runs the checks in a pytest subprocess some 40 times with identical inputs. Memoise `exp_gates._pytest` on everything the run can
    depend on (the arguments, the rows, the environment variables that steer pytest, every non-JSON file under the manifest directory); the logic around it
    (`run_pre`, `run_phase`, the freeze and the gate) still runs each time, and a changed file or argument is a new key, so it runs for real."""
    real = exp_gates._pytest

    def run(exp, extra, rows=None, workspace=None):
        extra = list(extra)
        out = extra[extra.index("--exp-collect-out") + 1] if "--exp-collect-out" in extra else None
        mdir = Path(exp.manifest_path).parent
        # the key covers: the pytest arguments (minus the output file), the rows, the workspace, the two pytest environment variables, the manifest's path,
        # and the name and sha of EVERY file under the manifest directory (the .json records too; __pycache__ skipped)
        files = tuple(sorted((p.relative_to(mdir).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest()) for p in mdir.rglob("*")
                             if p.is_file() and "__pycache__" not in p.parts))
        key = (tuple(x for x in extra if x != out), json.dumps(rows), str(workspace), os.environ.get("PYTEST_ADDOPTS"), os.environ.get("PYTEST_PLUGINS"), str(exp.manifest_path), files)
        if key not in _PYTEST_RUNS:
            r = real(exp, extra, rows, workspace)
            _PYTEST_RUNS[key] = (r, Path(out).read_bytes() if out and os.path.exists(out) else None)
        r, data = _PYTEST_RUNS[key]
        if out and data is not None:
            Path(out).write_bytes(data)
        return r
    monkeypatch.setattr(exp_gates, "_pytest", run)


def plumbing_counts(i, steps=40):
    return {"steps": steps, "ticks": 2210, "deaths": 2, "end_reason": "step_budget", "transport": "mcp", "step_grain": "call", "first_death_step": 14,
            "episodes": [{"steps": 14, "ticks": 610, "end": "terminated", "outcome": "death"}], "run_sha256": "%064x" % i, "turns_sha256": "%064x" % (i + 1000)}


@pytest.fixture
def fast_rehearsal(monkeypatch):
    """Small simulation counts and no pass band, so a rehearsal of the fixture world takes seconds. The freeze reads the same constants."""
    monkeypatch.setattr(exp_rehearsal, "SIMS", {"sharp_null": 60, "weak_null": 60, "effect": 60})
    monkeypatch.setattr(exp_rehearsal, "FPR_BAND", (0.0, 1.0))
    monkeypatch.setattr(exp_rehearsal, "CLEAR_NULL_MAX", 1.0)


_BODIES, _PLUMBING = {}, {}   # a rehearsal and a plumbing run are deterministic for the same inputs: made for real once per session, reused


def write_valid_records(exp, make_bin, scratch, **override):
    """Write rehearsal.json and plumbing.json beside the manifest, as the real tools would: the rehearsal from `exp_rehearsal.simulate` (the real
    simulation, run once per session for the same manifest and checks file), the plumbing record by `exp_rehearsal.write_plumbing` from a sealed
    scratch experiment this builds through the layer (frozen under the current stage_c files, complete under verify). `make_bin`: the `fake_bin`
    fixture; `scratch`: a directory outside any repository; `override` replaces record fields."""
    bin = make_bin({"%032x" % 0xc0: plumbing_counts(0), **{run_id(i): plumbing_counts(i) for i in range(1, 12)}})
    key = (exp.manifest_sha256, exp_rehearsal.checks_sha(exp), tuple(sorted(exp_rehearsal.SIMS.items())))
    if key not in _BODIES:
        _BODIES[key] = exp_rehearsal.simulate(exp, bin)
    rec = exp_rehearsal.finish_record(exp, _BODIES[key])
    assert rec["passed"], rec["problems"]
    exp_rehearsal.write_record(exp, dict(rec, **override))
    code = exp_rehearsal.code_pin()["sha256"]
    mdir = Path(exp.manifest_path).parent
    if code not in _PLUMBING:
        pe, m = plumbing_run(Path(scratch) / code[:8], bin)
        try:
            with mock.patch.dict(os.environ, {"GRUESIGHT_BIN": str(bin)}):
                exp_rehearsal.write_plumbing(exp, pe.workspace, m, experiment.load)
        finally:
            pe.close()
        _PLUMBING[code] = (mdir / exp_rehearsal.PLUMBING_NAME).read_bytes()
    (mdir / exp_rehearsal.PLUMBING_NAME).write_bytes(_PLUMBING[code])


def plumbing_run(scratch, bin, seal=True, pins=None):
    """A plumbing run's stand-in, built through the layer: an experiment of the fixture world's shape, frozen under the current stage_c files (`pins`
    replaces them), one complete ledger row per plan row, sealed by `finish` (not sealed with seal=False). Returns (the Exp, its manifest path)."""
    m = make_world(Path(scratch), "pl-" + Path(scratch).name, "plumb.toml")   # one experiment id per scratch directory
    m.write_text(m.read_text().replace("seed_order = 7\n", "seed_order = 7\nplumbing = true\n", 1))   # the twin of a real manifest
    pe = experiment.load(m)
    pins = pins if pins is not None else {"repo:" + p: {"what": "code", "root": "repo", "path": p, "sha256": exp_gates._sha(os.path.join(exp_gates.REPO_ROOT, p))}
                                          for p in exp_gates._walk("scripts/stage_c")}
    exp_gates.write_freeze(pe, {"format": exp_gates.FORMAT, "experiment": pe.id, "plan_sha256": exp_ledger.plan_sha256(pe.plan_rows()), "claims": {"plan-built": ["post", "pre"]}, "pins": pins})
    exp_ledger.start(pe)
    for p in pe.plan_rows():
        r = {k: p[k] for k in ("idx", "arm", "role", "chain", "seq", "checkpoint", "config_sha256", "nb_src", "step_budget", "manifest_sha256") if p[k] is not None}
        r.update(plumbing_counts(p["idx"]), status="ok", run_id=run_id(p["idx"]), model="haiku", freeze_sha=exp_ledger.freeze_sha(pe), binary_sha256="ab" * 32,
                 launcher_sha256="ab" * 32, surface_sha256="ab" * 32, cost=0.1, plumbing=True)
        exp_ledger.insert_row(pe, r)
    if seal:
        assert exp_finish.finish(pe, bin)["sealed"]
    return pe, m


def cheap_freeze(exp):
    """Write a freeze record that a started experiment and `verify` accept, without running the checks or walking a repository: the plan, the
    claims of the world's checks and no pins. Tests of the freeze itself build a real one (`frozen_world`)."""
    exp_gates.write_freeze(exp, {"format": exp_gates.FORMAT, "experiment": exp.id, "plan_sha256": exp_ledger.plan_sha256(exp.plan_rows()),
                                 "claims": {"plan-built": ["post", "pre"]}, "pins": {}})


def make_world(root, name="t1", manifest="experiment.toml"):
    """A game, two arms and a manifest under root, all paths in the manifest relative, so the same bytes work under any root."""
    root = Path(root)
    (root / "game" / "runs" / "ck").mkdir(parents=True, exist_ok=True)
    (root / "game" / "runs" / "ck" / "run.id").write_text(CK_ID + "\n")
    (root / "game" / "gruesight.toml").write_text('adapter = ["x"]\n')
    (root / "st" / "arms").mkdir(parents=True, exist_ok=True)
    (root / "st" / "arms" / "read.toml").write_text('preset = "read"\n')
    (root / "st" / "arms" / "learn.toml").write_text('preset = "learn"\n')
    (root / "st" / "prereg.md").write_text(PREREG)
    (root / "st" / "prereg_checks.py").write_text(CHECKS)
    (root / "st" / "base-rate.json").write_text(BASE_RATE)   # a small synthetic pilot output; the real pilot has not been run
    m = root / "st" / manifest
    m.write_text('name = "%s"\ngame = "../game"\nbinary_pin = "abc"\ncap_usd = 2.0\nseed_order = 7\nstep_budget = 40\nprereg = "prereg.md"\n'
                 '[guards]\nsession_ceiling_usd = 0.2\nmodel = "haiku"\n'
                 '[[checkpoint]]\nid = "L"\nrun = "../game/runs/ck"\ntick = 5\n'
                 '[[arm]]\nid = "none"\nconfig = "arms/read.toml"\nreaders = 2\n'
                 '[[arm]]\nid = "ref"\nconfig = "arms/read.toml"\nreaders = 2\nchains = 1\nwriters_per_chain = 1\nwriter_config = "arms/learn.toml"\n' % name + REHEARSAL % hashlib.sha256(BASE_RATE.encode()).hexdigest())
    return m


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    make_db(ws)
    add_runs(ws, *(run_id(i) for i in range(1, 40)))
    monkeypatch.setenv("GRUESIGHT_WORKSPACE", str(ws))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return ws


@pytest.fixture
def clock(monkeypatch):
    """A fixed commit, and a clock that counts seconds from 2026-01-02T03:04:05Z, so canonical bytes are reproducible."""
    ticks = iter(range(10_000))
    monkeypatch.setattr(exp_ledger, "now", lambda: "2026-01-02T03:%02d:%02dZ" % divmod(next(ticks), 60))
    monkeypatch.setattr(exp_ledger, "git_commit", lambda path: "c" * 40)


@pytest.fixture
def new_exp(workspace, tmp_path, clock):
    """new_exp(name) -> an unstarted Exp over its own manifest, in the shared workspace; all are closed at teardown."""
    made = []

    def make(name="t1", root=None):
        m = make_world(root or tmp_path / ("repo" if name == "t1" else "repo-" + name), name, "%s.toml" % name)
        e = experiment.load(m)
        cheap_freeze(e)   # freeze.json sits beside the manifest, so each experiment has its own directory
        made.append(e)
        return e
    yield make
    for e in made:
        e.close()


@pytest.fixture
def exp(new_exp):
    return new_exp()


@pytest.fixture
def started(exp):
    exp_ledger.start(exp)
    return exp


def ledger_row(i, **kw):
    r = {"idx": i, "arm": "none", "role": "reader", "status": "ok", "run_id": run_id(i), "steps": 10, "deaths": 1, "cost": 0.5}
    r.update(kw)
    return r


@pytest.fixture
def authorizer():
    """D16: for the connection's whole life, deny every table outside the layer's, ATTACH and schema changes. Records what was touched."""
    touched = set()
    deny = sqlite3.SQLITE_DENY
    ok = sqlite3.SQLITE_OK
    allowed_actions = {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_SAVEPOINT, sqlite3.SQLITE_RECURSIVE}
    table_actions = {sqlite3.SQLITE_READ, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}

    def cb(action, a1, a2, db, source):
        if action in table_actions:
            touched.add(a1)
            return ok if a1 in LAYER_TABLES else deny
        return ok if action in allowed_actions else deny   # ATTACH, DETACH, PRAGMA, CREATE_*, DROP_*, ALTER_TABLE ... are all denied
    hook = lambda c: c.set_authorizer(cb)
    exp_db.CONNECT_HOOKS.append(hook)
    yield touched
    exp_db.CONNECT_HOOKS.remove(hook)


FAKE_COMMANDS = r"""import json, os, sys
a = sys.argv[1:]
def opt(name):
    return a[a.index(name) + 1] if name in a else None
if a[0] in ("save-note", "replace-note"):   # one entry shaped like src/notebook.rs's Entry (run in evidence, `source` from --source); NOTE_FAIL=1 fails
    if os.environ.get("NOTE_FAIL"):
        sys.exit(1)
    text = a[-1]
    e = {"id": "n%d" % abs(hash(text) % 10**6), "fact": text, "evidence": [{"run": os.path.basename(opt("--run").rstrip("/")), "tick": 0, "event_ids": []}], "by": "agent",
         "created": "2026-01-02T03:04:05Z", "source": opt("--source")}
    if a[0] == "replace-note":
        e["replaces"] = a[-2]
    with open(opt("--notebook"), "a") as f:
        f.write(json.dumps(e) + "\n")
    print("noted %s" % e["id"])
elif a[0] == "recap":
    print("recap of %s" % a[1])
else:
    sys.stdout.write(open(opt("--notebook")).read())
"""


@pytest.fixture
def fake_bin(tmp_path):
    """fake_bin(counts) -> path of a script that serves run-counts JSON per run id from `counts` (run id -> dict); an unknown id exits 1."""
    def make(counts):
        d = tmp_path / "fakebin"
        d.mkdir(exist_ok=True)
        for f in d.glob("*.json"):
            f.unlink()
        for rid, c in counts.items():
            (d / (rid + ".json")).write_text(c if isinstance(c, str) else json.dumps(c))
        b = d / "gruesight"
        fake = d / "fake_commands.py"
        fake.write_text(FAKE_COMMANDS)
        init = "import sys; sys.path.insert(0, %r); import conftest; conftest.make_db(sys.argv[1])" % os.path.dirname(os.path.abspath(__file__))
        sha = hashlib.sha256(SCHEMA.read_bytes()).hexdigest()
        b.write_text('#!/bin/sh\n[ "$1" = schema-sha ] && { echo %s; exit 0; }\n'
                     '[ "$1" = version ] && [ "$2" = --json ] && { printf \'{"version":"0.1.0","core_sha":null,"schema_version":3,"schema_sha":"%s"}\\n\'; exit 0; }\n'
                     '[ "$1" = workspace ] && [ "$2" = init ] && exec "%s" -c "%s" "$GRUESIGHT_WORKSPACE"\n'
                     'case "$1" in save-note|replace-note|list-notes|recap) exec "%s" "%s" "$@";; esac\n'
                     '[ "$1" = notebook ] && exit 0\n'
                     '[ "$1" = run-counts ] && [ "$3" = --json ] && cat "%s/$2.json" 2>/dev/null\n' % (sha, sha, sys.executable, init, sys.executable, fake, d))
        b.chmod(b.stat().st_mode | stat.S_IEXEC)
        return b
    return make


@pytest.fixture
def real_checks():
    """Ask for this (or `fz`, which has it) to run the real `prereg_checks.py` under pytest; see `fast_checks`."""


@pytest.fixture(autouse=True)
def fast_checks(request, monkeypatch):
    """`verify` runs the `post` tests in a pytest subprocess (about a second each). The many tests of verify's other checks stub that run to a
    pass; a test that asks for `real_checks` or `fz` (the freeze world), and every subprocess a test starts, gets the real one."""
    if not {"real_checks", "fz"} & set(request.fixturenames):
        monkeypatch.setattr(exp_gates, "run_phase", lambda exp, phase, rows=None, collect_out=None, workspace=None: None)
