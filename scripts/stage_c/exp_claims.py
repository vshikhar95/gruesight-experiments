"""The pytest plugin that runs an experiment's `prereg_checks.py` (gates section 5). Loaded with `-p exp_claims`.
It registers the markers `claim(id)`, `pre` and `post`, the options `--exp-manifest` (required) and `--exp-collect-out` (write each collected
test's claims and phases as JSON), and the `ctx` fixture: the manifest as `experiment.load` returns it, the plan rows from the real `build`,
the real `experiment` and `experiment_analyze` modules; a `post` run also gets `rows` (the ledger rows, which `exp_gates` writes to stdin: a
check never opens the database). The plugin reads stdin when it is imported, before pytest captures it."""
import json, sys
from types import SimpleNamespace

import pytest

ROWS = json.loads(sys.stdin.read() or "null")


def pytest_addoption(parser):
    g = parser.getgroup("experiment")
    g.addoption("--exp-manifest", required=True)
    g.addoption("--exp-collect-out")


def pytest_configure(config):
    for m in ("claim(id): the claim in the prereg this check covers", "pre: runs at the freeze and at every start", "post: runs in the ledger check"):
        config.addinivalue_line("markers", m)


@pytest.hookimpl(tryfirst=True)   # before `-m` deselects: every collected test is recorded
def pytest_collection_modifyitems(config, items):
    out = config.getoption("--exp-collect-out")
    if out:
        found = [{"nodeid": i.nodeid, "claims": [m.args[0] if len(m.args) == 1 and isinstance(m.args[0], str) else None for m in i.iter_markers("claim")],
                  "phases": sorted(p for p in ("pre", "post") if i.get_closest_marker(p))} for i in items]
        with open(out, "w") as f:
            json.dump(found, f)


_BAD, _OK = {}, set()


def pytest_runtest_logreport(report):
    """Track each test's outcome: it passed only if its call passed (not xfail/xpass) and no phase skipped, failed or errored."""
    if hasattr(report, "wasxfail"):
        _BAD[report.nodeid] = "xfailed" if report.skipped else "xpassed"
    elif report.skipped:
        _BAD[report.nodeid] = "skipped"
    elif report.failed:
        _BAD[report.nodeid] = "failed" if report.when == "call" else "errored in %s" % report.when
    elif report.when == "call":
        _OK.add(report.nodeid)


def pytest_sessionfinish(session):
    """A phase passes only if every selected test PASSED: a skip, xfail, xpass or a test that never reported is a failure that names the test."""
    if session.config.option.collectonly:
        return
    notpassed = [(i.nodeid, _BAD.get(i.nodeid) or "did not run") for i in session.items if i.nodeid in _BAD or i.nodeid not in _OK]
    if notpassed and session.exitstatus == 0:
        session.exitstatus = 1
    tr = session.config.pluginmanager.get_plugin("terminalreporter")
    for n, o in notpassed:
        (tr.write_line if tr else print)("exp-not-passed: %s (%s)" % (n, o))


@pytest.fixture
def ctx(request):
    import experiment, experiment_analyze
    exp = experiment.load(request.config.getoption("--exp-manifest"))
    chains = {a["id"]: a["chains"] for a in exp.m["arm"]}
    return SimpleNamespace(exp=exp, manifest=exp.m, plan=exp.plan_rows(), rows=ROWS, experiment=experiment, experiment_analyze=experiment_analyze,
                           chain_ids=lambda arm: list(range(1, chains[arm] + 1)))
