"""G1 the freeze and G2 the start gate (gates sections 5 and 8, design D5, D11; stdlib only, the checks run under pytest).
The freeze pins everything an experiment's result depends on in `freeze.json` beside the manifest; the gate refuses unless what is about to run
is what was frozen. Both fail closed: a pin that cannot be computed or compared is a refusal, never a pass.
Order of use: `freeze` (once, before the first run), `gate` (every relay start), `exp_ledger.start` (writes the freeze record's sha into the
experiment's row, which never changes: a changed freeze needs a new experiment name; there are no departures).

The pin set is computed, never typed (`pin_set`): every file under scripts/stage_c, note-methods, probes, players/claude-mcp and schema
(sorted; `__pycache__` and `.DS_Store` skipped); every path a note-method or probe declaration lists in `files` (and an `after_run` argument
that is a file in the repository); the manifest, the prereg, `prereg_checks.py` and the arm configs; the binary; the binary's `schema-sha`
(must equal the sha of schema/workspace.sql); each checkpoint run's `run_sha256`. A frozen file is also refused if git does not hold it clean."""
import hashlib, json, os, shlex, sqlite3, subprocess, sys, tempfile, tomllib

import exp_export, exp_ledger, exp_prereg, exp_runstore, note_method
from exp_db import ExperimentError

STAGE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(STAGE))   # tests point this at a scratch tree
FORMAT = exp_ledger.FREEZE_FORMAT
REFUSED_EXIT = 6
PINNED_DIRS = (("code", "scripts/stage_c"), ("note-method", "note-methods"), ("probe", "probes"), ("player", "players/claude-mcp"), ("schema", "schema"))


def pinned_dirs(exp):
    """(what, dir) of every directory the freeze pins for this experiment: PINNED_DIRS (players/claude-mcp always: writers use it, and old pin sets stay identical) plus the launcher folder of every other
    connector an arm uses (players/codex, players/rig, players/langchain)."""
    import experiment   # the loader imports this module
    extra = sorted({experiment.player_of(exp, a["id"])["launcher_dir"] for a in exp.m["arm"]} - {d for _, d in PINNED_DIRS})
    return PINNED_DIRS + tuple(("player", d) for d in extra)


SKIP_DIRS = {"__pycache__", ".pytest_cache"}
# freeze.json and status.json are written by the tools, so a pinned directory that holds the manifest directory must not pin them (the record cannot contain its own sha)
SKIP_FILES = {".DS_Store"}
TOOL_FILES = {"freeze.json", "status.json", "rehearsal.json", "plumbing.json"}   # skipped by name in the manifest's own directory only (rehearsal.json and plumbing.json are pinned by name in pin_set)
CHECKS_NAME = "prereg_checks.py"
PYTEST_TIMEOUT = 900


def _sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError as e:
        raise ExperimentError("cannot read %s: %s" % (path, e)) from e


def _rel(path):
    """The path relative to the repository root (realpaths), refused when it lies outside it."""
    r = os.path.relpath(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)), os.path.realpath(REPO_ROOT))   # a symlink is keyed by its own path
    if r == ".." or r.startswith(".." + os.sep):
        raise ExperimentError("%s is outside the repository %s, so it cannot be pinned portably" % (path, REPO_ROOT))
    return r.replace(os.sep, "/")


def _walk(directory, manifest_dir=None):
    """Repo-relative paths of every file under REPO_ROOT/directory, sorted; a directory that does not exist is empty."""
    out, root = [], os.path.realpath(REPO_ROOT)
    for dp, dn, fn in os.walk(os.path.join(REPO_ROOT, directory)):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        for d in dn:
            if os.path.islink(os.path.join(dp, d)):
                raise ExperimentError("%s is a symlinked directory inside a pinned directory: its files cannot be pinned" % _rel(os.path.join(dp, d)))
        for f in sorted(fn):
            p = os.path.join(dp, f)
            if f in SKIP_FILES or (f in TOOL_FILES and manifest_dir and os.path.realpath(dp) == manifest_dir):
                continue
            if f.endswith(".pyc"):
                raise ExperimentError("%s is byte-code outside __pycache__ inside a pinned directory: delete it" % _rel(p))
            if os.path.islink(p) and os.path.commonpath([os.path.realpath(p), root]) != root:
                raise ExperimentError("%s is a symlink pointing outside the repository" % _rel(p))
            out.append(_rel(p))   # a symlink is pinned under its own path with its target's bytes
    return sorted(out)


def _declared(path):
    """The repo-relative files a note-method or probe declaration (TOML) pins besides itself: its `files`, and any `after_run` argument
    that is a file in the repository (the interpreter and plain arguments are not)."""
    try:
        with open(os.path.join(REPO_ROOT, path), "rb") as f:
            d = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ExperimentError("declaration %s: %s" % (path, e)) from e
    files = d.get("files", [])
    if not isinstance(files, list) or not all(isinstance(x, str) for x in files):
        raise ExperimentError("declaration %s: `files` must be a list of paths" % path)
    out = []
    for f in files:
        p = os.path.join(REPO_ROOT, f)
        if not os.path.isfile(p):
            raise ExperimentError("declaration %s names %s, which does not exist" % (path, f))
        out.append(_rel(p))
    run = d.get("after_run", [])
    if not isinstance(run, list) or not all(isinstance(x, str) for x in run):
        raise ExperimentError("declaration %s: `after_run` must be a list of strings" % path)
    out += [_rel(os.path.join(REPO_ROOT, x)) for x in run[1:] if os.path.isfile(os.path.join(REPO_ROOT, x))]
    return out


def pin_set(exp, bin):
    """{key: {"what", "root", "path" (not for a value), "sha256"}}. Raises ExperimentError when any pin cannot be computed. `bin`: the binary
    in hand. If the experiment's pinned binary exists, that is what is pinned, and `bin` must be that file or have its bytes; before the
    first run (no pinned copy yet) it is `bin`, the file the relay will copy."""
    pins = {}

    def add(what, root, path, sha):
        pins.setdefault("%s:%s" % (root, path) if path else what, {"what": what, "root": root, "sha256": sha, **({"path": path} if path else {})})

    for what, d in pinned_dirs(exp):
        for p in _walk(d, os.path.realpath(os.path.dirname(exp.manifest_path))):
            add(what, "repo", p, _sha(os.path.join(REPO_ROOT, p)))
            if what in ("note-method", "probe") and p.endswith(".toml"):
                for q in _declared(p):
                    add("declared-file", "repo", q, _sha(os.path.join(REPO_ROOT, q)))
    m = exp.m
    mdir = os.path.dirname(exp.manifest_path)
    for f in sorted(os.listdir(mdir)):   # a conftest.py or helper beside the manifest is loaded by pytest
        if f.endswith(".py") and os.path.isfile(os.path.join(mdir, f)):
            if os.path.islink(os.path.join(mdir, f)) and os.path.commonpath([os.path.realpath(os.path.join(mdir, f)), os.path.realpath(REPO_ROOT)]) != os.path.realpath(REPO_ROOT):
                raise ExperimentError("%s is a symlink pointing outside the repository" % _rel(os.path.join(mdir, f)))
            add("manifest-dir-code", "repo", _rel(os.path.join(mdir, f)), _sha(os.path.join(mdir, f)))
    for what, path in [("manifest", exp.manifest_path), ("prereg", m.get("prereg")), ("checks", os.path.join(os.path.dirname(exp.manifest_path), CHECKS_NAME))] + \
            [("arm-config", a[k]) for a in m["arm"] for k in ("config", "writer_config") if k in a]:
        if path is None:
            raise ExperimentError("the manifest has no `prereg`")
        add(what, "repo", _rel(path), _sha(path))
    for what, path in [("rehearsal", os.path.join(mdir, "rehearsal.json")), ("plumbing", os.path.join(mdir, "plumbing.json"))] + \
            ([("base-rate", m["rehearsal"]["base_rate"])] if m.get("rehearsal") else []):
        if os.path.isfile(path):
            add(what, "repo", _rel(path), _sha(path))
    pinned = exp_runstore.pinned_bin(exp)
    target = str(bin)
    if os.path.isfile(pinned):
        if os.path.realpath(target) != os.path.realpath(pinned) and _sha(target) != _sha(pinned):
            raise ExperimentError("the binary in hand (%s) is not the experiment's pinned binary (%s)" % (target, pinned))
        target = pinned
    add("binary", "experiment", "bin/gruesight", _sha(target))
    schema = exp_runstore.schema_sha(target, workspace=exp.workspace)
    add("binary-schema-sha", "binary", None, schema)
    for c in m["checkpoint"]:
        rid = exp_runstore.checkpoint_run_id(c["run"])
        counts = exp_runstore.run_counts(target, rid, workspace=exp.workspace)
        if not isinstance(counts.get("run_sha256"), str):
            raise ExperimentError("run-counts %s has no run_sha256" % rid)
        pins["checkpoint:%s" % c["id"]] = {"what": "checkpoint", "root": "run", "path": rid, "sha256": counts["run_sha256"]}
    return pins


def _git(*args):
    r = subprocess.run(["git", "--literal-pathspecs", "-C", REPO_ROOT, *args], capture_output=True)
    if r.returncode != 0:
        raise ExperimentError("git %s failed: %s" % (args[0], r.stderr.decode(errors="replace").strip()[:200]))
    return r.stdout.decode(errors="replace")


def not_committed(paths):
    """Problems for repo-relative `paths` that git does not hold, or holds modified. Any git failure raises (a refusal)."""
    paths = sorted(set(paths))
    if not paths:
        return []
    tracked = set(_git("ls-files", "-z", "--", *paths).split("\0"))
    bad = ["%s is not committed" % p for p in paths if p not in tracked]
    dirty = [l[3:] for l in _git("status", "--porcelain", "--untracked-files=all", "--", *paths).splitlines() if not l.startswith("??")]
    return bad + ["%s has uncommitted changes" % p for p in sorted(set(dirty))]


def _pytest(exp, extra, rows=None, workspace=None):
    """Run the experiment's prereg_checks.py under pytest with the exp_claims plugin; rows (a list) reach `ctx.rows` through stdin.
    Returns the CompletedProcess; ExperimentError when it cannot run at all."""
    mdir = os.path.dirname(exp.manifest_path)
    checks = os.path.join(mdir, CHECKS_NAME)
    if not os.path.isfile(checks):
        raise ExperimentError("no %s beside the manifest" % CHECKS_NAME)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}   # either could narrow the selection
    env.update(PYTHONPATH=STAGE, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1")
    if workspace is not None:   # the rehearsal points the checks at its scratch workspace, never the real one
        env["GRUESIGHT_WORKSPACE"] = str(workspace)
    cmd = [sys.executable, "-P", "-m", "pytest", "-p", "no:cacheprovider", "-p", "exp_claims", "--strict-markers", "-q", "-c", os.devnull, "--rootdir", mdir,
           "--exp-manifest", exp.manifest_path, *extra, checks]
    try:
        return subprocess.run(cmd, input=json.dumps(rows) if rows is not None else "", capture_output=True, text=True, timeout=PYTEST_TIMEOUT, env=env, cwd=mdir)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExperimentError("pytest did not run: %s" % e) from e


def run_phase(exp, phase, rows=None, collect_out=None, workspace=None):
    """Run the `pre` or `post` tests. Returns None when they pass, else one string: every other exit fails (a crash, a missing pytest, and
    exit 5, no tests collected, included). `collect_out`: a file for every collected test's claims and phases (exp_claims)."""
    r = _pytest(exp, ["-m", phase] + (["--exp-collect-out", collect_out] if collect_out else []), rows, workspace)
    if r.returncode == 0:
        return None
    lines = r.stdout.strip().splitlines() + r.stderr.strip().splitlines()
    tail = " | ".join([l for l in lines if l.startswith("exp-not-passed:")] + lines[-6:])
    return "the `%s` tests did not pass (pytest exit %d%s): %s" % (phase, r.returncode, ", no tests collected" if r.returncode == 5 else "", tail[:900])


def run_pre(exp):
    """(claims, problem): one pytest run of the `pre` tests that also records every collected test. `claims` is {claim id: sorted phases}, or None
    when a collected test is not a tagged check (no claim marker, no `pre` or `post` marker) or nothing could be collected; `problem` is a
    string of newline-joined reasons for a failure of either kind, or None."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "collected.json")
        bad = run_phase(exp, "pre", collect_out=out)
        try:
            with open(out) as f:
                found = json.load(f)
        except (OSError, ValueError):
            return None, "\n".join(filter(None, [bad, "no tests could be collected from %s" % CHECKS_NAME]))
    claims, problems = {}, []
    for t in found:
        ok = [c for c in t["claims"] if isinstance(c, str)]
        if not t["claims"] or len(ok) != len(t["claims"]):
            problems.append("test %s has no claim marker (or one that is not a single id)" % t["nodeid"])
        elif not t["phases"]:
            problems.append("test %s has neither a `pre` nor a `post` marker" % t["nodeid"])
        for c in ok:
            claims.setdefault(c, set()).update(t["phases"])
    return (None if problems else {c: sorted(p) for c, p in sorted(claims.items())}), "\n".join(problems + ([bad] if bad else [])) or None


def _arg(got, flag, value=None):
    """Whether the recorded argv has `flag` (followed by `value`, when given)."""
    return got is not None and flag in got and (value is None or got[got.index(flag) + 1:][:1] == [value])


def _probe(d, script, argv_of, extra, model, args):
    """Run launcher `script` (with `args`) in the environment `extra` (a fake CLI first on its PATH records argv_of): (exit status, recorded argv or None). model None: GRUESIGHT_MODEL unset."""
    env = {"PATH": d + os.pathsep + "/usr/bin:/bin", "HOME": d, "FAKE_ARGV": argv_of, "TMPDIR": d, **extra}
    if model is not None:
        env["GRUESIGHT_MODEL"] = model
    if os.path.exists(argv_of):
        os.remove(argv_of)
    r = subprocess.run([script, *args], env=env, capture_output=True, timeout=60)
    return r.returncode, open(argv_of).read().split("\n") if os.path.exists(argv_of) else None


def _fake(path, body):
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


def _player_problems(exp, p):
    """Why the launcher of player `p` (experiment.player_of) cannot run its model the way the relay will launch it: an argv probe with a fake CLI or fake `gruesight play`, then (unless
    RELAY_CHILD replaces the launcher, as in tests) the checks that need the operator's own environment."""
    c, model, script = p["connector"], p["model"], os.path.join(REPO_ROOT, p["launcher"])
    if not os.access(script, os.X_OK):
        return ["%s is missing or not executable: the relay cannot launch the player" % p["launcher"]]
    out, real = [], not os.environ.get("RELAY_CHILD")
    with tempfile.TemporaryDirectory() as d:
        argv = os.path.join(d, "argv")
        os.mkdir(os.path.join(d, "run"))
        fake_bin = os.path.join(d, "gruesight")
        try:
            if c == "claude-cli":
                _fake(os.path.join(d, "claude"), 'printf "%s\\n" "$@" > "$FAKE_ARGV"\n')
                for what, extra in (("a player", {}), ("a writer call", {"RUN_MODE": "writer"})):   # a fresh `ask` call is the note method's writer
                    rc, got = _probe(d, script, argv, {"MCP_TOOL_TIMEOUT": "1", **extra}, model, ["1", "probe"])
                    if rc != 0 or not _arg(got, "--model", model):
                        out.append("the launcher does not pass --model %s for %s (exit %d)" % (model, what, rc))
                rc, got = _probe(d, script, argv, {"MCP_TOOL_TIMEOUT": "1"}, None, ["1", "probe"])
            elif c == "codex-cli":
                _fake(os.path.join(d, "codex"), 'printf "%%s\\n" "$@" >> %s\n' % shlex.quote(argv))   # run-child.sh hands on neither FAKE_ARGV nor HOME, so the path is written into the fake
                _fake(fake_bin, '[ "$1" = mcp-timeouts ] && echo 1000\nexit 0\n')
                os.mkdir(os.path.join(d, ".codex"))
                open(os.path.join(d, ".codex", "auth.json"), "w").write("{}")
                env = {"GRUESIGHT_BIN": fake_bin, "GRUESIGHT_RUN": os.path.join(d, "run"), "GRUESIGHT_WALL_SECS": str(p["wall_secs"])}
                rc, got = _probe(d, script, argv, env, model, ["1", "probe", "--output-format", "json"])
                if rc != 0 or not _arg(got, "-m", model):
                    out.append("the Codex launcher does not pass -m %s (exit %d)" % (model, rc))
                rc, got = _probe(d, script, argv, env, None, ["1", "probe", "--output-format", "json"])
            else:   # rig and langchain take the same settings: one passes them to `gruesight play`, the other to play.py through its own interpreter
                program = "play" if c == "rig" else os.path.join(os.path.dirname(script), "play.py")
                _fake(fake_bin, 'printf "%s\\n" "$@" > "$FAKE_ARGV"\n')
                env = {"GRUESIGHT_BIN": fake_bin, "GRUESIGHT_RUN": os.path.join(d, "run"), "GRUESIGHT_PROVIDER": p["provider"], "GRUESIGHT_MAX_COST_USD": "0.5",
                       "GRUESIGHT_MAX_TOKENS": str(p["max_tokens"] or ""), "GRUESIGHT_BASE_URL": p["base_url"] or "", "GRUESIGHT_API_KEY_ENV": p["key_env"] or "",
                       "GRUESIGHT_ALLOW_PAID": "1" if p["allow_paid"] else "", "GRUESIGHT_LANGCHAIN_PYTHON": fake_bin}
                rc, got = _probe(d, script, argv, env, model, ["1", "probe", "--output-format", "json"])
                cost_optional = p["provider"] == "openai-chat" and bool(p["max_tokens"])
                want_cost = not (c == "rig" and p["provider"] == "nvidia")
                if rc != 0 or not (_arg(got, program) and _arg(got, "--provider", p["provider"]) and _arg(got, "--model", model)
                                   and (_arg(got, "--max-cost-usd", "0.5") if want_cost else not _arg(got, "--max-cost-usd"))
                                   and _arg(got, "--allow-unknown-cost") == cost_optional
                                   and (not p["max_tokens"] or _arg(got, "--max-tokens", str(p["max_tokens"])))
                                   and _arg(got, "--allow-paid") == p["allow_paid"]
                                   and (not p["base_url"] or _arg(got, "--base-url", p["base_url"]))
                                   and (not p["key_env"] or _arg(got, "--api-key-env", p["key_env"]))):
                    out.append("the %s launcher does not call `play --provider %s --model %s ...` as the manifest says (exit %d)" % (c, p["provider"], model, rc))
                rc, got = _probe(d, script, argv, env, None, ["1", "probe", "--output-format", "json"])
            if rc == 0 or got is not None:
                out.append("the launcher starts a player with no GRUESIGHT_MODEL: it must refuse")
        except (OSError, subprocess.TimeoutExpired) as e:
            out.append("the launcher could not be tried: %s" % e)
    if real and c == "codex-cli" and not _nonempty(os.path.expanduser("~/.codex/auth.json")):
        out.append("~/.codex/auth.json is missing or empty: run `codex login` (the Codex player uses that login)")
    if real and c == "langchain":
        out += _langchain_problems()
    if real and p["key_env"] and not os.environ.get(p["key_env"]):
        out.append("%s is not set or is empty in this environment: the relay passes it to the %s player by name (e.g. `set -a; . ./.env; set +a` before starting it)" % (p["key_env"], p["provider"]))
    return out


def _langchain_problems():
    """The LangChain player's own environment exists and holds the versions its folder pins (play.py checks the same, but only once a run is under way)."""
    py = os.path.join(REPO_ROOT, ".venv-langchain", "bin", "python")
    if not os.access(py, os.X_OK):
        return ["the LangChain player's environment .venv-langchain is missing: run `make langchain`"]
    r = subprocess.run([py, "-I", os.path.join(REPO_ROOT, "players", "langchain", "play.py"), "--check"], capture_output=True, text=True, timeout=120)
    return [] if r.returncode == 0 else ["the LangChain player's environment cannot be used: %s" % (r.stderr.strip().splitlines() or ["no message"])[-1]]


def _nonempty(path):
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False


def _play_flags_problems(exp, players):
    """`$BIN play --help` must list every flag the rig launcher passes (the binary the relay will use)."""
    flags = ["--provider", "--model", "--max-turns", "--max-acts", "--max-cost-usd", "--max-tokens", "--base-url", "--api-key-env", "--allow-paid", "--resume", "--ask", "--record"]
    if any(p["connector"] == "rig" and p["provider"] == "openai-chat" and p["max_tokens"] for p in players):
        flags.append("--allow-unknown-cost")
    bin = exp_runstore.resolve_bin(exp)
    try:
        r = subprocess.run([bin, "play", "--help"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return ["`%s play --help` did not run: %s" % (bin, e)]
    return ["`%s play` has no flag %s (the rig launcher passes it)" % (bin, f) for f in flags if f not in r.stdout]


def launch_problems(exp):
    """Why the manifest's players cannot run the way the relay will launch them (a list; empty = they can). Checked before anything is spent, for every manifest (an exploratory run costs money too):
    `guards.model` is a non-empty string (the writer default), and each distinct player (experiment.player_of: connector, model, provider ...) passes `_player_problems`: its launcher, run
    with a fake CLI first on its PATH, passes the model, and refuses to launch with no GRUESIGHT_MODEL; unless RELAY_CHILD replaces the launcher, the key variable or the Codex login must exist in
    this environment and, for rig, `play --help` must list the flags used. The declared note methods' models and ceilings against the guards are `note_method.guard_problems`."""
    import experiment   # the loader imports this module
    model = exp.m["guards"].get("model")
    if not isinstance(model, str) or not model.strip():
        return ["guards.model is not set: the player's model is pinned from it (--model) and nothing is launched without one"]
    out, seen = [], []
    for a in exp.m["arm"]:
        p = experiment.player_of(exp, a["id"])
        if p not in seen:
            seen.append(p)
            out += _player_problems(exp, p)
    if any(p["connector"] == "rig" for p in seen) and not os.environ.get("RELAY_CHILD"):
        out += _play_flags_problems(exp, seen)
    return out


def rehearsal_problems(exp):
    """Gates section 5's "the rehearsal and the plumbing case pass on the current files": `rehearsal.json` and `plumbing.json` beside the manifest are
    present, made for this manifest, plan, base-rate evidence and these stage_c files, and passed (exp_rehearsal.problems). Nothing is asked of an
    exploratory manifest."""
    if exp.m.get("exploratory"):
        return []
    import exp_rehearsal   # imported here: exp_rehearsal imports this module
    return exp_rehearsal.problems(exp)


def read_freeze(exp):
    """(record, sha) of the freeze record. Raises ExperimentError when it is missing, not JSON or not a record of this format."""
    try:
        with open(exp_ledger.freeze_path(exp), "rb") as f:
            data = f.read()
        rec = json.loads(data)
    except (OSError, ValueError) as e:
        raise ExperimentError("the freeze record %s cannot be read: %s" % (exp_ledger.freeze_path(exp), e)) from e
    if not isinstance(rec, dict) or rec.get("format") != FORMAT or [k for k in ("plan_sha256", "claims", "pins") if k not in rec]:
        raise ExperimentError("the freeze record %s is not a format-%d record" % (exp_ledger.freeze_path(exp), FORMAT))
    return rec, hashlib.sha256(data).hexdigest()


def write_freeze(exp, record):
    """Write the record atomically as canonical JSON beside the manifest. Returns its sha."""
    data = exp_ledger.canon(record).encode("utf-8")
    exp_export.atomic_write(os.path.dirname(exp.manifest_path), exp_ledger.FREEZE_NAME, data)
    return hashlib.sha256(data).hexdigest()


def freeze(exp, bin):
    """G1. Refuses (ExperimentError, one reason per line) unless every D and A item of the prereg is tagged, every tag has a check and every check
    a tag, every `pre` test passes, the rehearsal hook passes, and every pinned file is committed and unmodified. Then writes freeze.json and
    returns (record, sha). Refuses an exploratory manifest and an existing freeze.json (delete it only before the first run)."""
    if exp.m.get("exploratory"):
        raise ExperimentError("%s is exploratory: it is never frozen" % exp.id)
    if os.path.exists(exp_ledger.freeze_path(exp)):
        raise ExperimentError("%s already exists: a changed freeze needs a new experiment name (delete it only before the first run)" % exp_ledger.freeze_path(exp))
    if not exp.m.get("prereg"):
        raise ExperimentError("the manifest has no `prereg`")
    try:
        with open(exp.m["prereg"], encoding="utf-8") as f:
            ids, manual, problems = exp_prereg.parse(f.read())
    except (OSError, UnicodeDecodeError) as e:
        raise ExperimentError("the prereg cannot be read: %s" % e) from e
    claims, bad = run_pre(exp)
    problems += bad.splitlines() if bad else []
    problems += ["claim %s has no check" % c for c in ids if c not in (claims or {})] + ["the check for claim %s has no tag in the prereg" % c for c in (claims or {}) if c not in ids]
    problems += rehearsal_problems(exp)
    problems += note_method.guard_problems(exp.m, REPO_ROOT)
    problems += note_method.writerless_problems(exp.m)
    problems += launch_problems(exp)
    if problems:
        raise ExperimentError("\n".join(problems))
    pins = pin_set(exp, bin)
    problems = not_committed([p["path"] for p in pins.values() if p["root"] == "repo"])
    if problems:
        raise ExperimentError("\n".join(problems))
    record = {"format": FORMAT, "experiment": exp.id, "frozen_at": exp_ledger.now(), "git_commit": exp_ledger.git_commit(REPO_ROOT), "prereg": _rel(exp.m["prereg"]),
              "plan_sha256": exp_ledger.plan_sha256(exp.plan_rows()), "claims": claims, "manual": manual, "pins": pins,
              "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version}   # recorded only: gates section 5 shows them in the record and says nothing about comparing them
    return record, write_freeze(exp, record)


def _diff_pins(frozen, now):
    out = ["pin %s changed (frozen %s, now %s)" % (k, frozen[k]["sha256"][:12], now[k]["sha256"][:12]) for k in sorted(frozen.keys() & now.keys()) if frozen[k] != now[k]]
    return out + ["pin %s is not in the freeze record (a new file under a pinned directory, or a new input)" % k for k in sorted(now.keys() - frozen.keys())] \
        + ["pin %s is in the freeze record and gone now" % k for k in sorted(frozen.keys() - now.keys())]


def gate(exp, bin):
    """G2. Returns the reasons to refuse (a list of strings; empty means go). Refuses when the experiment's latest seal event is a seal (a
    resume would spend money the database then rejects); and, unless the manifest is exploratory, when the freeze record is missing,
    uncommitted or changed since the experiment started, the plan or a pin differs from the freeze, the collected claims differ from
    `freeze.json["claims"]`, or a `pre` test does not pass. Anything that cannot be computed or compared is a reason, never a pass."""
    reasons = []

    def attempt(what, f):
        try:
            got = f()
        except Exception as e:   # fail closed, a bug included
            reasons.extend("%s: %s" % (what, l) for l in str(e).splitlines() or [type(e).__name__])
            return None
        return got
    state = attempt("seal history", lambda: exp_ledger.gate_state(exp))
    if state and state[0] and state[0]["event"] == "seal":
        reasons.append("experiment %s is sealed: a resume would spend money the database rejects (unseal it with a reason first)" % exp.id)
    reasons += attempt("launcher", lambda: launch_problems(exp)) or []   # every manifest: an exploratory run spends money too
    reasons += attempt("note methods", lambda: note_method.writerless_problems(exp.m)) or []   # every manifest: a method that would never run spends money too
    if exp.m.get("exploratory"):
        return reasons
    rec = attempt("freeze record", lambda: read_freeze(exp))
    if rec is None:
        return reasons
    rec, sha = rec
    if state and state[1] and state[2] != sha:
        reasons.append("the freeze record changed: the experiment started under %s, freeze.json is %s" % (state[2], sha))
    for p in attempt("freeze record", lambda: not_committed([_rel(exp_ledger.freeze_path(exp))])) or []:
        reasons.append("the freeze record changed: %s" % p)
    plan = attempt("plan", lambda: exp_ledger.plan_sha256(exp.plan_rows()))
    if plan and plan != rec["plan_sha256"]:
        reasons.append("the plan differs from the freeze (frozen %s, now %s)" % (rec["plan_sha256"][:12], plan[:12]))
    reasons += attempt("note methods", lambda: note_method.guard_problems(exp.m, REPO_ROOT)) or []
    pins = attempt("pins", lambda: pin_set(exp, bin))
    if pins is not None:
        reasons += _diff_pins(rec["pins"], pins)
    got = attempt("pre tests", lambda: run_pre(exp))
    if got:
        claims, bad = got
        if claims is not None and claims != rec["claims"]:
            reasons.append("the collected claims differ from the freeze: frozen %s, now %s" % (json.dumps(rec["claims"], sort_keys=True), json.dumps(claims, sort_keys=True)))
        reasons += bad.splitlines() if bad else []
    return reasons
