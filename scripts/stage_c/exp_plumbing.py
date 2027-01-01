#!/usr/bin/env python3
"""The plumbing run of a real manifest: `plumbing_run.sh MANIFEST [--keep]` (docs/study-gates.md section 7, docs/experiment-howto.md section 6).
A real frozen experiment needs a plumbing record: proof that a `plumbing = true` twin of the same plan shape ran end to end through the REAL relay on the mock
game, sealed, and verified complete under the current code. This module derives the twin from the real manifest by code, builds a scratch workspace and a scratch
copy of the repository around it, runs the real `relay.sh` with a stub player, and writes `plumbing.json` beside the real manifest with `experiment.py plumbing`.
Nothing is mocked but the game (tests/mock_adapter.py) and the model (stub_child.sh, which plays through the real MCP connector).

How the twin is derived (`twin_manifest`, `twin_arm_configs`):
  kept as they are   seed_order, order, step_budget, exclude, binary_pin (the plumbing run needs the very binary the real run will pin), arm ids and order, readers, chains,
                     writers_per_chain, checkpoint (id), notebooks_from, note_method, probe, step_budget and every run setting (goal, goal_text, lose, tick_budget, budget_shown, claims_told, note_limit, turn_cap,
                     step_deadline_secs, rebuild_secs, continue_until_budget, max_resumes, told_placement, why, history_steps), at the top level and per arm; [guards] model, writer_model, writer_ceiling_usd and a numeric reflect_ceiling_usd (a note
                     method's declaration must agree with them)
  replaced           name -> <name>-plumbing; game -> the mock game; cap_usd -> enough for the stub's costs; prereg -> a one-claim prereg and checks (TWIN_PREREG, TWIN_CHECKS);
                     session_ceiling_usd -> 0.20 (the stub's sessions cost 0.03); a reflect ceiling that is not a number -> the ceiling of the note method's declaration;
                     each checkpoint -> a fresh closed run on the mock game (with the real one's mode, facts and strictness) forked at tick 20 (the real tick is not shape); each arm config -> the real config's `preset`,
                     `mode`, `strict`, `window`, `memory` and `who` only (a game's facts, lexicon, limits and data policy do not exist on the mock game)
  left out           exploratory, rehearsal, stop_at, plumbing of the real manifest (a plumbing twin is frozen without a rehearsal or a record)
What the twin therefore does not exercise: the real game, the real model and prompts (the declarations' files are pinned and read, but the stub answers), a disguise's leak
check (no lexicon), the content of any model's answer (the stub answers a play, a resume and a fresh `ask` call with canned results), and the real step deadline."""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exp_gates, exp_rehearsal, exp_runstore, experiment, note_method
from exp_db import ExperimentError

TWIN_TICK = 20          # the mock game's checkpoint is played 2 x 20 ticks and forked at 20
SESSION_CEILING = 0.20  # the stub's play costs 0.03, its resumes 0.02 at most
CONFIG_KEYS = ("preset", "mode", "strict", "window", "memory", "who")   # the keys of a run config a twin keeps (src/settings.rs RunConfig minus what needs a game's files)
TWIN_PREREG = """# plumbing twin prereg

## D, Data strategy

- The plan is built from the manifest. {C:plan-built}

## A, Answer strategy

| item | value |
|---|---|
| ledger rows exist at the ledger check | {C:plan-built} |
"""
TWIN_CHECKS = """import pytest


@pytest.mark.claim("plan-built")
@pytest.mark.pre
def test_plan_is_built(ctx):
    assert ctx.plan and ctx.plan == ctx.experiment.build(ctx.exp)


@pytest.mark.claim("plan-built")
@pytest.mark.post
def test_ledger_rows_are_given(ctx):
    assert ctx.rows is not None
"""


class PlumbingError(Exception):
    pass


def _v(x):
    """A TOML value for a str, bool, int, float, list or table of those (JSON's strings and numbers are TOML's)."""
    if isinstance(x, dict):
        return "{ %s }" % ", ".join("%s = %s" % (json.dumps(k), _v(v)) for k, v in x.items())
    if isinstance(x, list):
        return "[%s]" % ", ".join(_v(i) for i in x)
    return json.dumps(x)


def arm_config_name(arm, key):
    return "arms/%s%s.toml" % (arm["id"], "-writer" if key == "writer_config" else "")


def twin_arm_configs(exp):
    """{path relative to the twin's directory: file text} of every arm config of the twin: the real config cut to CONFIG_KEYS (see the module docstring)."""
    import tomllib
    out = {}
    for a in exp.m["arm"]:
        for key in ("config", "writer_config"):
            if key in a:
                real = tomllib.loads(Path(a[key]).read_text(encoding="utf-8"))
                out[arm_config_name(a, key)] = "".join("%s = %s\n" % (k, _v(real[k])) for k in CONFIG_KEYS if k in real) or "# no preset: the arm's settings are the base's\n"
    return out


def _guards(exp):
    g, m = exp.m["guards"], exp.m
    decls = note_method.arm_declarations(m)
    out = {"session_ceiling_usd": SESSION_CEILING, "model": g["model"]}
    for k in ("writer_model", "writer_ceiling_usd"):
        if k in g:
            out[k] = g[k]
    rc = g.get("reflect_ceiling_usd")
    if isinstance(rc, (int, float)):
        out["reflect_ceiling_usd"] = rc
    elif decls:   # an unresolved ceiling ("3x pilot median", or absent): the twin takes the declaration's own, which is what the guards must equal
        out["reflect_ceiling_usd"] = next(note_method.roles(d)["player"][1] for _, _, d in decls if "player" in note_method.roles(d))
    return out


def stub_costs(exp):
    """(play cost, resume cost) the stub charges: 0.03 and 0.02, or less when a ceiling of the twin's guards is lower."""
    ceilings = [v for k, v in _guards(exp).items() if k.endswith("ceiling_usd") and k != "session_ceiling_usd"]
    return 0.03, min([0.02] + [c / 2 for c in ceilings])


def twin_manifest(exp, checkpoint_runs):
    """The text of the twin's manifest for the loaded real manifest `exp`. `checkpoint_runs` maps each real checkpoint id to the path of its mock-game run (a closed run in
    the twin's game). The twin lives in `<repo>/stp/` beside its `arms/`, `prereg.md` and `prereg_checks.py`, and its game is two directories up (`../../game`)."""
    m = exp.m
    if m.get("plumbing") or m.get("exploratory"):
        raise PlumbingError("%s is %s manifest: a plumbing record is for a real (frozen) experiment" % (exp.id, "a plumbing" if m.get("plumbing") else "an exploratory"))
    # The mock game has none of the real game's events: its runs get a goal and a loss that never come, so they play as many steps as the real plan allows.
    never = {"goal": "coin[at=-1]", "lose": "coin[at=-2]"}
    n = len(exp.plan_rows())
    top = [("name", m["name"] + "-plumbing"), ("game", "../../game"), ("binary_pin", m["binary_pin"]), ("cap_usd", round(1 + 0.1 * n, 2)), ("seed_order", m["seed_order"])]
    top += [(k, never.get(k, m[k])) for k in ("step_budget", "order", "exclude") + experiment.RUN_SETTINGS if k in m]
    top += [("plumbing", True), ("prereg", "prereg.md")]
    lines = ["%s = %s" % (k, _v(v)) for k, v in top] + (["[player]"] + ["%s = %s" % (k, _v(v)) for k, v in m["player"].items()] if "player" in m else []) + ["[guards]"] + ["%s = %s" % (k, _v(v)) for k, v in _guards(exp).items()]
    for c in m["checkpoint"]:
        lines += ["[[checkpoint]]", "id = %s" % _v(c["id"]), "run = %s" % _v(str(checkpoint_runs[c["id"]])), "tick = %d" % TWIN_TICK]
    for a in m["arm"]:
        lines += ["[[arm]]"]
        kept = [("id", a["id"]), ("config", arm_config_name(a, "config")), ("readers", a["readers"])]
        if a["chains"]:
            kept += [("chains", a["chains"]), ("writers_per_chain", a["writers_per_chain"]), ("writer_config", arm_config_name(a, "writer_config"))]
        kept += [(k, never.get(k, a[k])) for k in ("checkpoint", "notebooks_from", "note_method", "probe", "step_budget") + experiment.RUN_SETTINGS if k in a]
        lines += ["%s = %s" % (k, _v(v)) for k, v in kept]
        if "player" in a:   # the twin plays through the same connector, so its pins and launch checks are the real ones'
            lines += ["[arm.player]"] + ["%s = %s" % (k, _v(v)) for k, v in a["player"].items()]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the run

def checkpoint_flags(run_dir):
    """`gruesight new` flags that give a twin's checkpoint the real checkpoint's mode, facts and strictness, read from its header (the first line of its trace.jsonl). A fork can only tighten
    facts and strictness and never change the mode, so a checkpoint made with other ones could not be forked by the arms that use it (the `told` and `assisted` presets). [] when the header cannot be read."""
    try:
        h = json.loads(Path(run_dir, "trace.jsonl").read_text(encoding="utf-8").split("\n", 1)[0])
    except (OSError, ValueError):
        return []
    if not isinstance(h, dict):
        return []
    flags = ["--mode", h["mode"]] if isinstance(h.get("mode"), str) else []
    if isinstance(h.get("facts"), list) and h["facts"] and all(isinstance(f, str) for f in h["facts"]):
        flags += ["--facts", ",".join(h["facts"])]
    return flags + (["--strict"] if h.get("strict") is True else [])


def _sh(argv, env, what, cwd=None, out=None):
    """Run a step; its output goes to `out` (a path) or is returned. A non-zero exit is a PlumbingError naming the step and the end of its output."""
    r = subprocess.run([str(a) for a in argv], env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    text = r.stdout + r.stderr
    if out:
        Path(out).write_text(text)
    if r.returncode != 0:
        raise PlumbingError("%s failed (exit %d):\n%s" % (what, r.returncode, "\n".join(text.rstrip().splitlines()[-25:])))
    return r.stdout


def _copy_repo(src, dst, exp):
    """The parts of the checkout the freeze pins, and every file a note method or probe the manifest names lists in `files` (it may lie anywhere in the repository), copied as they are now,
    uncommitted changes included."""
    ignore = shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc", ".DS_Store")
    pinned = [d for _, d in exp_gates.pinned_dirs(exp) if not d.startswith("scripts/")]   # the freeze's own list (scripts/ is copied whole), plus players/claude
    for d in dict.fromkeys(["scripts", "players/claude", *pinned]):
        if (src / d).is_dir():
            shutil.copytree(src / d, dst / d, ignore=ignore)
    for _, _, decl in note_method.arm_declarations(exp.m):
        for f in decl.get("files", []):
            if not (dst / f).exists():
                (dst / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / f, dst / f)


def run(manifest, keep=False, out=print):
    """Plumbing-run `manifest`; returns the scratch directory when `keep`. Raises PlumbingError (the reason) or ExperimentError (a manifest that does not load)."""
    real = experiment.load(manifest)
    repo = Path(exp_gates.REPO_ROOT)
    bin_ = exp_runstore.resolve_default_bin()
    if not os.access(bin_, os.X_OK):
        raise PlumbingError("no binary at %s (set GRUESIGHT_BIN or RELAY_SRC_BIN)" % bin_)
    sha = exp_gates._sha(bin_)
    if not sha.startswith(real.m["binary_pin"]):
        raise PlumbingError("the binary %s (sha256 %s) is not the manifest's binary_pin %s: the plumbing run must use the binary the experiment will pin" % (bin_, sha[:16], real.m["binary_pin"]))
    twin_manifest(real, {c["id"]: "x" for c in real.m["checkpoint"]})   # refuses a plumbing or exploratory manifest before anything is built
    s = Path(os.path.realpath(tempfile.mkdtemp(prefix="plumbing-")))
    try:
        out("plumbing: scratch directory %s" % s)
        env = {k: v for k, v in os.environ.items() if k not in ("GRUESIGHT_WORKSPACE", "CLAUDE_CODE_SESSION_ID", "RELAY_CHILD", "GRUESIGHT_BIN")}
        env.update(GRUESIGHT_WORKSPACE=str(s / "ws"), RELAY_NO_OTEL="1", RELAY_SRC_BIN=bin_, PY=sys.executable)
        (s / "ws").mkdir()
        game, tr = s / "game", s / "repo"
        (game).mkdir()
        (game / "gruesight.toml").write_text('adapter = ["python3", "%s", "--flights"]\nhash_interval = 30\n' % (repo / "tests" / "mock_adapter.py"))
        _sh([bin_, "workspace", "init"], env, "workspace init")
        _sh([sys.executable, "-I", repo / "scripts" / "stage_c" / "experiment.py", "init"], env, "experiment init")
        cks = {}
        for c in real.m["checkpoint"]:   # one finished mock-game run per checkpoint, played 2 x TWIN_TICK ticks
            made = _sh([bin_, "new", game, "--start", "level1", "--seed", "0"] + checkpoint_flags(c["run"]), env, "making checkpoint %s" % c["id"])
            run_dir = next((l[4:] for l in made.splitlines() if l.startswith("run ")), None)
            if not run_dir or not os.path.isdir(run_dir):
                raise PlumbingError("making checkpoint %s: `new` printed no run directory" % c["id"])
            for _ in range(2):
                _sh([bin_, "act", run_dir, "--game", game, "hold", "right", str(TWIN_TICK)], env, "playing checkpoint %s" % c["id"])
            _sh([bin_, "close", run_dir, "--reason", "closed_by_harness", "--game", game], env, "closing checkpoint %s" % c["id"])
            cks[c["id"]] = run_dir
        _copy_repo(repo, tr, real)
        st = tr / "stp"
        (st / "arms").mkdir(parents=True)
        (st / "plumbing.toml").write_text(twin_manifest(real, cks))
        for rel, text in twin_arm_configs(real).items():
            (st / rel).write_text(text)
        (st / "prereg.md").write_text(TWIN_PREREG)
        (st / "prereg_checks.py").write_text(TWIN_CHECKS)
        git = ["git", "-C", tr, "-c", "core.hooksPath=/dev/null", "-c", "user.email=plumbing@localhost", "-c", "user.name=plumbing", "-c", "commit.gpgsign=false"]
        _sh(git + ["init", "-q"], env, "git init")
        _sh(git + ["add", "-A"], env, "git add")
        _sh(git + ["commit", "-q", "-m", "plumbing twin"], env, "git commit")
        twin = st / "plumbing.toml"
        tool = [sys.executable, "-I", tr / "scripts" / "stage_c" / "experiment.py"]
        fenv = dict(env, GRUESIGHT_BIN=bin_)
        _sh(tool + ["freeze", twin], fenv, "freezing the twin")
        _sh(git + ["add", "-A"], env, "git add")
        _sh(git + ["commit", "-q", "-m", "freeze the twin"], env, "git commit")
        # the stub player: the same stub test_relay.sh uses, its control file answering for the twin's guards
        stub, ctl, tdir = s / "stub.sh", s / "ctl", s / "stubdir"
        tdir.mkdir()
        src = (tr / "scripts" / "stage_c" / "stub_child.sh").read_text()
        stub.write_text(src.replace("@CTL@", str(ctl)).replace("@T@", str(tdir)).replace("@HERE@", str(tr)))
        stub.chmod(0o755)
        play, resume = stub_costs(real)
        ctl.write_text("COST=%s\nRCOST=%s\nPNOTES=1\n" % (play, resume))   # MODEL is left unset: the stub reports the model the harness asked for
        plan = real.plan_rows()
        out("plumbing: the twin of %s: %d arms, %d runs (%d writers, %d readers), note methods %s, on the mock game" % (
            real.id, len(real.m["arm"]), len(plan), sum(r["role"] == "writer" for r in plan), sum(r["role"] == "reader" for r in plan),
            sorted({a["note_method"] for a in real.m["arm"] if "note_method" in a}) or "none"))
        renv = dict(env, RELAY_CHILD=str(stub))
        try:
            _sh([tr / "scripts" / "stage_c" / "relay.sh", "--experiment", twin], renv, "the relay run of the twin", out=s / "relay.out")
        except PlumbingError as e:
            raise PlumbingError(str(e) + ("\n(the relay's whole output: %s/relay.out)" % s if keep else "\n(run again with --keep for the relay's whole output and the scratch workspace)")) from None
        if (tdir / "bad").exists():
            raise PlumbingError("the stub saw a bad call:\n%s" % (tdir / "bad").read_text())
        out("plumbing: the relay played the twin to its end (exit 0)" + ("; its output is %s/relay.out" % s if keep else ""))
        _sh(tool + ["verify", twin], fenv, "verify of the twin")
        out("plumbing: verify says complete; the twin is sealed")
        _sh([sys.executable, "-I", Path(__file__).with_name("experiment.py"), "plumbing", manifest, "--from", s / "ws", twin], fenv, "writing the plumbing record")
        out("plumbing: wrote %s" % (Path(os.path.dirname(real.manifest_path)) / exp_rehearsal.PLUMBING_NAME))
        return s if keep else None
    finally:
        if keep:
            out("plumbing: scratch kept at %s (workspace %s/ws, twin %s/repo/stp/plumbing.toml)" % (s, s, s))
        else:
            shutil.rmtree(s, ignore_errors=True)


def main(a):
    keep = "--keep" in a
    a = [x for x in a if x != "--keep"]
    if len(a) != 1:
        print("usage: plumbing_run.sh [--keep] MANIFEST   (see scripts/stage_c/exp_plumbing.py)", file=sys.stderr)
        return 2
    try:
        run(a[0], keep)
    except PlumbingError as e:
        print("plumbing: FAILED: %s" % e, file=sys.stderr)
        return 1
    except ExperimentError as e:
        print("plumbing: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
