#!/usr/bin/env python3
"""Study manifest loader and plan generator for `relay.sh --experiment` (stdlib only, python >= 3.11).
usage: experiment.py init            create (or verify) $GRUESIGHT_WORKSPACE/experiments.db
       experiment.py env MANIFEST    print shell assignments (eval'd by relay.sh); writes nothing
       experiment.py start MANIFEST  insert the experiment's row in the workspace database (again with the same manifest: no change)
       experiment.py plan MANIFEST   print the plan, one canonical JSON row per line (writes nothing; no plan.jsonl exists anywhere)
       experiment.py row MANIFEST    one ledger row from the JSON object on stdin (what only the caller knows; see exp_row.py), counts from
                                     `run-counts`; prints the inserted row. Binary: $GRUESIGHT_BIN, else <experiment dir>/bin/gruesight
       experiment.py export MANIFEST write <experiment dir>/records.jsonl from the current seal (sealed experiments only), print path and sha
       experiment.py base-rate MANIFEST  write base-rate.json beside the manifest from the sealed rows (a pilot's output for [rehearsal] base_rate); print path and the file's sha256
       experiment.py verify MANIFEST print the verdict as JSON; exit 0 only when it is `complete` (binary: $GRUESIGHT_BIN, else <experiment dir>/bin/gruesight)
       experiment.py finish MANIFEST [--no-seal]  verify, seal when the verdict is complete or stopped_at_cap, rewrite status.json (exp_finish.py); exit 0 when the
                                     experiment is sealed (with --no-seal: when it could be), 7 when it is not (verify failed or rows missing), 2 when there is nothing to read
       experiment.py unseal MANIFEST --reason TEXT   append an `unseal` event and rewrite status.json
       experiment.py freeze MANIFEST write freeze.json beside the manifest (G1, exp_gates.py): claim tags, the `pre` tests, the pin set; exit 2 with each reason when refused
       experiment.py rehearse MANIFEST [--keep]  the dress rehearsal (exp_rehearsal.py): simulate the ledger in a scratch workspace, write rehearsal.json beside the manifest, print the
                                     diagnosis; exit 0 only when it passed (--keep leaves the scratch workspace and prints its path). Binary: $GRUESIGHT_BIN, else the pinned one
       experiment.py plumbing MANIFEST --from WORKSPACE RUN_MANIFEST   write plumbing.json beside MANIFEST from evidence: WORKSPACE holds the experiment of RUN_MANIFEST sealed, with
                                     MANIFEST's plan shape, verify complete, frozen under the current stage_c files (plumbing_run.sh builds that evidence and calls this)
       experiment.py gate MANIFEST   the start gate (G2): freeze record, pins, claims and `pre` tests match, and the experiment is not sealed; exit 6 with each reason on its own line when refused
                                     (binary: $GRUESIGHT_BIN, else <experiment dir>/bin/gruesight). Order of use: freeze (once), gate (every relay start), start
       experiment.py tsv MANIFEST    the plan, built in memory, as tab-separated lines for relay.sh ("-" = empty):
                                idx arm role chain seq ckrun cktick config config_sha256 nb nb_src
       experiment.py --test          self-check

The manifest is validated strictly (unknown keys are an error). Every path in it is resolved against the manifest's dir and confined
(realpath + commonpath, the idea of settings.rs `confine`) to the manifest's dir or the game's runs dir.
Plan: the writer chains first (arm order, chain order, a chain's writers in sequence on one notebook under
<experiment dir>/notebooks/<arm>-c<k>.jsonl, empty at the start), then the readers, shuffled by random.Random(seed_order);
with `order = "balanced"` the readers go by largest deficit instead (_balanced); reader j of an arm reads chain j % chains + 1 (own copy of that chain's final notebook), or an empty notebook when the arm has no chains;
a transfer arm (notebooks_from = "<arm>") reads that arm's chain notebooks the same way."""
import hashlib, json, os, random, re, shlex, sys, tomllib
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # relay.sh runs this file with python -I, which adds no script directory
import exp_db, exp_ledger, exp_rehearsal, note_method, exp_row, exp_runstore, exp_verify
from exp_db import ExperimentError, connect, with_write   # the database half lives in exp_db.py and exp_ledger.py; re-exported here
from exp_ledger import canonical_bytes, insert_row, rows, seal, snapshot, start, unseal

NUM = (int, float)
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*$")
# the run settings the relay writes into each run's `[store]` table (relay_lib `runconfig`); each may be set at the top level of the manifest (all arms) and per arm (an arm's value wins)
SETTING_TYPES = {"goal": (str, 0), "goal_text": (str, 0), "lose": (str, 0), "tick_budget": (int, 0), "budget_shown": (str, 0), "claims_told": (bool, 0), "note_limit": (int, 0), "turn_cap": (int, 0), "step_deadline_secs": (int, 0), "rebuild_secs": (int, 0),
                 "continue_until_budget": (bool, 0), "max_resumes": (int, 0), "told_placement": (str, 0), "why": (bool, 0), "history_steps": (int, 0)}
RUN_SETTINGS = tuple(SETTING_TYPES)
# the binary's own rules for the same settings (src/settings.rs `StoreCfg::check`, `MAX_NOTE_LIMIT`); test_cross_language_constants.py reads that source and compares
BUDGET_SHOWN = ("hidden", "start", "every_step")
TOLD_PLACEMENT = ("help", "system", "every_turn")
MAX_NOTE_LIMIT = 4000
TOP = {"name": (str, 1), "game": (str, 1), "binary_pin": (str, 1), "cap_usd": (NUM, 1), "stop_at": (NUM, 0), "seed_order": (int, 1), "step_budget": (int, 0),
       "guards": (dict, 1), "checkpoint": (list, 1), "arm": (list, 1), **SETTING_TYPES,
       "order": (str, 0),
       "plumbing": (bool, 0),   # plumbing = true: the twin of a real manifest that plumbing_run.sh derives and runs once on the mock game to produce its plumbing record. It is frozen like a real one but needs no rehearsal or plumbing record (which is the circle this breaks), and `analyse` refuses it
       "exploratory": (bool, 0),   # exploratory = true: ad hoc runs; `experiment_analyze.analyse` refuses the experiment
       "prereg": (str, 0),   # the pre-registration (markdown, path relative to the manifest): claim tags in its D and A sections (exp_prereg.py); required to freeze
       "rehearsal": (dict, 0),   # [rehearsal]: the dress rehearsal's model and the pilot evidence it cites (exp_rehearsal.py); required to freeze
       "player": (dict, 0),   # [player]: who plays (PLAYER, CONNECTORS); an arm's [arm.player] overrides it key by key
       "exclude": (list, 0)}   # exclude = [optional rule names] (exp_verify.OPTIONAL_RULES; default leak and zero_act; invalid rows are always excluded), the rows `exp_verify.excluded` leaves out
# order = "balanced" | "shuffled" (default shuffled): the reader runs' order, docs/study-gates.md section 6
GUARDS = {"session_ceiling_usd": (NUM, 1), "reflect_ceiling_usd": (NUM + (str,), 0), "model": (str, 1),
          "writer_model": (str, 0),   # writer_model: the model of lmgame-reflect writer calls (default: model)
          "writer_ceiling_usd": (NUM, 0)}   # writer_ceiling_usd: cost limit of one lmgame writer call (default: the reflect ceiling)
CK = {"id": (str, 1), "run": (str, 1), "tick": (int, 1)}
# the player table ([player] and [arm.player]); `player_in` is the one resolver (docs/experiment-howto.md, "Who plays")
PLAYER = {"connector": (str, 0), "model": (str, 0), "provider": (str, 0), "base_url": (str, 0), "api_key_env": (str, 0), "max_tokens": (int, 0), "allow_paid": (bool, 0), "wall_secs": (int, 0)}
# calls: what the launcher can do after a run, for a note method or a probe: "resume" (continue the player's session) and "ask" (a fresh question, no tools)
CONNECTORS = {"claude-cli": {"calls": ("ask", "resume"), "transport": "mcp", "launcher": "players/claude-mcp/run-child.sh", "provider": "anthropic", "cost_basis": "reported"},
              "codex-cli": {"calls": ("ask", "resume"), "transport": "mcp", "launcher": "players/codex/relay-child.sh", "provider": "openai", "cost_basis": "subscription"},
              "rig": {"calls": ("ask", "resume"), "transport": "tool_loop", "launcher": "players/rig/run-child.sh"},
              "langchain": {"calls": ("ask", "resume"), "transport": "mcp", "launcher": "players/langchain/run-child.sh"}}
# API providers supported by both `rig` (`gruesight play`) and `langchain`: (default key variable, cost basis).
# NVIDIA's hosted models are a trial service: limited in rate, not charged ("trial": the cost of 0 is not a price).
# Direct providers (`gemini`, `anthropic`, `openai-responses`) report no cost, so no dollar ceiling could hold.
COMMON_API_PROVIDERS = {
    "openrouter": ("OPENROUTER_API_KEY", "reported"),
    "nvidia": ("NVIDIA_API_KEY", "trial"),
    "openai-chat": ("OPENAI_API_KEY", "reported"),
    "local": (None, "local"),
}
API_PROVIDERS = {"rig": COMMON_API_PROVIDERS, "langchain": COMMON_API_PROVIDERS}
KEY_ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
UNSAFE_KEY_ENVS = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TERM", "IFS", "ENV", "BASH_ENV"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
NVIDIA_HOST = "integrate.api.nvidia.com"
LOCAL_BASE_URL = "http://localhost:11434/v1"   # src/play.rs: the default of `local` (Ollama)
ARM = {"id": (str, 1), "config": (str, 1), "readers": (int, 1), "chains": (int, 0), "writers_per_chain": (int, 0), "writer_config": (str, 0),
       "checkpoint": (str, 0), "notebooks_from": (str, 0),
       "step_budget": (int, 0),
       "note_method": (str, 0), "probe": (str, 0), "player": (dict, 0),
       **SETTING_TYPES}   # the run's [store] settings (relay.sh writes them into each run's config; absent = the binary's default; the relay's turn cap default is 3 x the step budget)
# note_method / probe: the id of note-methods/<id>.toml / probes/<id>.toml the arm's runs use after the run (note_method.py); notebooks_from: a transfer arm's readers read another arm's chain notebooks; step_budget: the arm's, else the manifest's, else none




def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def norm_sha(path):
    """sha256 of the normalized TOML: loaded, then json.dumps(sort_keys=True)."""
    with open(path, "rb") as f:
        return sha_bytes(json.dumps(tomllib.load(f), sort_keys=True).encode())


def confine(path, roots, what):
    """realpath(path) must lie under one of roots (realpath'd): refuses absolute paths elsewhere, `..` and symlinks that escape."""
    c = os.path.realpath(path)
    for r in roots:
        r = os.path.realpath(r)
        if os.path.commonpath([c, r]) == r:
            return c
    raise ExperimentError("%s: %s resolves outside %s" % (what, path, " and ".join(os.path.realpath(r) for r in roots)))


def check(d, spec, where):
    if not isinstance(d, dict):
        raise ExperimentError("%s: not a table" % where)
    for k in d:
        if k not in spec:
            raise ExperimentError("%s: unknown key %r" % (where, k))
    for k, (t, req) in spec.items():
        if k not in d:
            if req:
                raise ExperimentError("%s: missing key %r" % (where, k))
            continue
        if not isinstance(d[k], t) or (isinstance(d[k], bool) and bool not in (t if isinstance(t, tuple) else (t,))):
            raise ExperimentError("%s: %r has the wrong type" % (where, k))


def check_settings(d, where):
    """The binary's rules for the run settings in `d` (the manifest's top level or one arm), so a manifest it would refuse at the first session is refused at the load: budget_shown is
    one of BUDGET_SHOWN, note_limit is 1..MAX_NOTE_LIMIT, turn_cap, step_deadline_secs, rebuild_secs, max_resumes and history_steps are at least 1, told_placement is one of TOLD_PLACEMENT."""
    if "budget_shown" in d and d["budget_shown"] not in BUDGET_SHOWN:
        raise ExperimentError("%s: budget_shown must be one of %s, not %r" % (where, ", ".join(BUDGET_SHOWN), d["budget_shown"]))
    if "told_placement" in d and d["told_placement"] not in TOLD_PLACEMENT:
        raise ExperimentError("%s: told_placement must be one of %s, not %r" % (where, ", ".join(TOLD_PLACEMENT), d["told_placement"]))
    if "note_limit" in d and not 1 <= d["note_limit"] <= MAX_NOTE_LIMIT:
        raise ExperimentError("%s: note_limit must be from 1 to %d characters, not %d" % (where, MAX_NOTE_LIMIT, d["note_limit"]))
    for k in ("goal", "lose"):   # `kind` or `kind[key=value]`; whether the game reports the kind is known when the first run is made
        if k in d and not re.fullmatch(r"[^\[\]\s]+(\[[^=\[\]]+=[^\[\]]+\])?", d[k]):
            raise ExperimentError("%s: %s must be an event, `kind` or `kind[key=value]`, not %r" % (where, k, d[k]))
    if "goal_text" in d and not (d["goal_text"].strip() and len(d["goal_text"]) <= 300 and d["goal_text"].isprintable()):
        raise ExperimentError("%s: goal_text must be one line of 1 to 300 characters" % where)
    for k in ("tick_budget", "turn_cap", "step_deadline_secs", "rebuild_secs", "max_resumes", "history_steps"):
        if k in d and d[k] < 1:
            raise ExperimentError("%s: %s must be at least 1, not %d" % (where, k, d[k]))


def has_player(m):
    """Whether the manifest has any player table: then every ledger row must say who played (exp_verify)."""
    return "player" in m or any("player" in a for a in m["arm"])


def player_in(m, arm_id):
    """The one resolver of who plays an arm, from the validated manifest dict `m` (`player_of` takes an Exp). [player] and [arm.player] merge key by key, the arm wins; no table means claude-cli
    with guards.model. Returns connector, model, provider (who serves the model), base_url, allow_paid, wall_secs and what follows from them: transport (the run's [store] transport), launcher
    (repo-relative script), launcher_dir, cost_basis (stamped by the harness, never the child's word) and key_env (the variable the relay passes through by name). Refuses what cannot run."""
    arm = next(a for a in m["arm"] if a["id"] == arm_id)
    p = {**m.get("player", {}), **arm.get("player", {})}
    where = "arm %s" % arm_id
    c = p.get("connector", "claude-cli")
    if c not in CONNECTORS:
        raise ExperimentError("%s: player connector must be one of %s, not %r" % (where, ", ".join(CONNECTORS), c))
    model = p.get("model", m["guards"]["model"] if c == "claude-cli" else None)
    if not isinstance(model, str) or not model.strip():
        raise ExperimentError("%s: player model is required for connector %s" % (where, c))
    for k in ("provider", "base_url", "api_key_env", "max_tokens", "allow_paid"):
        if k in p and c not in API_PROVIDERS:
            raise ExperimentError("%s: player %s is for connectors %s only, not %s" % (where, k, " and ".join(API_PROVIDERS), c))
    if ("wall_secs" in p) != (c == "codex-cli") or p.get("wall_secs", 1) < 1:
        raise ExperimentError("%s: player wall_secs is required (at least 1) for connector codex-cli and refused for the others: Codex has no turn or cost cap, so the wall time ends it" % where)
    if "max_tokens" in p and p["max_tokens"] < 1:
        raise ExperimentError("%s: player max_tokens must be at least 1, not %d" % (where, p["max_tokens"]))
    provider, key_env, basis, base_url, max_tokens = CONNECTORS[c].get("provider"), None, CONNECTORS[c].get("cost_basis"), p.get("base_url"), p.get("max_tokens")
    if c in API_PROVIDERS:
        provider = p.get("provider")
        if provider not in API_PROVIDERS[c]:
            raise ExperimentError("%s: %s needs a player provider, one of %s (the others report no cost, so no cap could hold), not %r" % (where, c, ", ".join(API_PROVIDERS[c]), provider))
        key_env, basis = API_PROVIDERS[c][provider]
        if provider == "openai-chat" and max_tokens is not None:
            basis = "unreported"
        if "api_key_env" in p:
            if provider == "local":
                raise ExperimentError("%s: player api_key_env is not allowed for provider local; use provider = \"openai-chat\" for authenticated endpoints" % where)
            k = p["api_key_env"]
            if not KEY_ENV_RE.fullmatch(k) or k in UNSAFE_KEY_ENVS or k.startswith(("LD_", "DYLD_", "PYTHON", "GRUESIGHT_")):
                raise ExperimentError("%s: player api_key_env must be a safe uppercase env var name like DEEPSEEK_API_KEY (never a raw key)" % where)
            key_env = k
        if base_url is None and provider == "local":
            base_url = LOCAL_BASE_URL
        if base_url is not None:
            u = urlparse(base_url)
            if u.scheme not in ("http", "https") or not u.netloc:
                raise ExperimentError("%s: player base_url must be an http(s) URL, not %r" % (where, base_url))
            host = (u.hostname or "").rstrip(".").lower()
            if provider != "openrouter" and (host == "openrouter.ai" or host.endswith(".openrouter.ai")):
                raise ExperimentError("%s: use provider = \"openrouter\" for openrouter.ai so OpenRouter's paid-model spend guard applies" % where)
            if provider == "local" and host not in LOOPBACK_HOSTS:
                raise ExperimentError("%s: player base_url for provider local must be a loopback host (localhost, 127.0.0.1, ::1); use provider = \"openai-chat\" for remote servers" % where)
            if provider == "nvidia" and host != NVIDIA_HOST:
                raise ExperimentError("%s: provider nvidia is for NVIDIA's hosted trial endpoint (%s) only; use provider = \"openai-chat\" with base_url and api_key_env for other hosts" % (where, NVIDIA_HOST))
            if provider == "openai-chat" and "api_key_env" not in p:
                raise ExperimentError("%s: player base_url with provider openai-chat requires api_key_env so the default key is not sent to another host" % where)
        if "allow_paid" in p and provider != "openrouter":
            raise ExperimentError("%s: player allow_paid is for provider openrouter only" % where)
        if provider == "openrouter":   # the rules of `gruesight play` (src/play.rs run) and players/langchain/play.py, refused here before anything is spent
            if not model.endswith(":free") and not p.get("allow_paid"):
                raise ExperimentError("%s: %s is not a `:free` model: set allow_paid = true to pay for it" % (where, model))
            if p.get("allow_paid") and model.endswith(":free"):
                raise ExperimentError("%s: allow_paid is for paid (non-`:free`) models only; %s is already free" % (where, model))
            if p.get("allow_paid") and m["guards"]["session_ceiling_usd"] <= 0:
                raise ExperimentError("%s: allow_paid needs guards.session_ceiling_usd > 0 (the cost cap passed to every session)" % where)
    if c == "langchain":   # settings that only `gruesight play` carries out: refused, so that no run is recorded under a condition its player never had
        for k, plain in (("told_placement", "help"), ("why", False)):
            if arm.get(k, m.get(k, plain)) != plain:
                raise ExperimentError("%s: %s = %s is for connector rig only, not langchain" % (where, k, json.dumps(arm.get(k, m.get(k)))))
    return {"connector": c, "calls": CONNECTORS[c].get("calls", ()), "model": model, "provider": provider, "base_url": base_url, "max_tokens": max_tokens, "allow_paid": bool(p.get("allow_paid")), "wall_secs": p.get("wall_secs"),
            "transport": CONNECTORS[c]["transport"], "launcher": CONNECTORS[c]["launcher"], "launcher_dir": os.path.dirname(CONNECTORS[c]["launcher"]), "cost_basis": basis, "key_env": key_env}


def player_of(exp, arm_id):
    return player_in(exp.m, arm_id)


def check_players(m):
    """The player tables' own keys, each arm's resolved player, and one transport for the whole experiment (verify's uniformity rule, early: it fails before any spend)."""
    for where, t in [("[player]", m.get("player"))] + [("[arm.player] of %s" % a["id"], a.get("player")) for a in m["arm"]]:
        if t is not None:
            check(t, PLAYER, where)
    transports = {}
    for a in m["arm"]:
        transports.setdefault(player_in(m, a["id"])["transport"], []).append(a["id"])
    if len(transports) > 1:
        raise ExperimentError("the arms mix transports %s: one experiment pins one transport (claude-cli, codex-cli and langchain use mcp, rig uses tool_loop): run them as two experiments and compare them in MLflow"
                              % "; ".join("%s: arms %s" % (t, ", ".join(ids)) for t, ids in sorted(transports.items())))


def _load(manifest):
    """(validated manifest dict, resolved paths dict) for the manifest file."""
    mpath = os.path.realpath(manifest)
    mdir = os.path.dirname(mpath)
    raw = open(mpath, "rb").read()
    try:
        m = tomllib.loads(raw.decode())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ExperimentError("manifest: %s" % e)
    check(m, TOP, "manifest")
    check(m["guards"], GUARDS, "[guards]")
    for kind, spec in (("checkpoint", CK), ("arm", ARM)):
        for i, x in enumerate(m[kind]):
            check(x, spec, "[[%s]] #%d" % (kind, i))
    if not ID.match(m["name"]):
        raise ExperimentError("name %r is not a plain identifier" % m["name"])
    if m.get("plumbing") and m.get("exploratory"):
        raise ExperimentError("a plumbing manifest is frozen, so it cannot also be exploratory")
    if m.get("order", "shuffled") not in ("balanced", "shuffled"):
        raise ExperimentError('order must be "balanced" or "shuffled", not %r' % m["order"])
    if not all(isinstance(x, str) and x in exp_verify.OPTIONAL_RULES for x in m.get("exclude", [])):
        raise ExperimentError("exclude must list rule names from %s (invalid rows are always excluded)" % ", ".join(exp_verify.OPTIONAL_RULES))
    if not (0 < m.get("stop_at", 0.8) <= 1) or m["cap_usd"] <= 0:
        raise ExperimentError("cap_usd must be > 0 and stop_at in (0, 1]")
    if any(b <= 0 for b in [m.get("step_budget", 1)] + [a.get("step_budget", 1) for a in m["arm"] if isinstance(a, dict)]):
        raise ExperimentError("step_budget must be > 0")
    if not m["checkpoint"] or not m["arm"]:
        raise ExperimentError("need at least one [[checkpoint]] and one [[arm]]")
    check_settings(m, "manifest")
    for a in m["arm"]:
        check_settings(a, "arm %s" % a["id"])
        budget, cap = a.get("step_budget", m.get("step_budget")), a.get("turn_cap", m.get("turn_cap"))
        if budget is not None and cap is not None and cap < budget:   # the harness would end every run at the cap, before the budget could be spent
            raise ExperimentError("arm %s: turn_cap %d is below the step budget %d: every run would end at the turn cap" % (a["id"], cap, budget))
    for kind, items in (("checkpoint", m["checkpoint"]), ("arm", m["arm"])):
        ids = [x["id"] for x in items]
        if len(set(ids)) != len(ids) or not all(ID.match(i) for i in ids):
            raise ExperimentError("[[%s]] ids must be unique plain identifiers: %s" % (kind, ids))
    check_players(m)
    gdir = os.path.realpath(os.path.join(mdir, m["game"]))
    gcfg = os.path.join(gdir, "gruesight.toml")
    try:
        runs = tomllib.load(open(gcfg, "rb")).get("runs_dir", "runs")
    except OSError:
        raise ExperimentError("no gruesight.toml in the game dir %s" % gdir)
    runs_dir = os.path.realpath(os.path.join(gdir, runs))
    roots = [mdir, runs_dir]
    res = lambda p, what: confine(p if os.path.isabs(p) else os.path.join(mdir, p), roots, what)
    for c in m["checkpoint"]:
        c["run"] = res(c["run"], "checkpoint %s run" % c["id"])
        if c["tick"] < 0:
            raise ExperimentError("checkpoint %s: negative tick" % c["id"])
    if "prereg" in m:
        m["prereg"] = res(m["prereg"], "prereg")
    cks = {c["id"]: c for c in m["checkpoint"]}
    exp_rehearsal.check_table(m, res)
    for a in m["arm"]:
        a["config"] = res(a["config"], "arm %s config" % a["id"])
        a.setdefault("chains", 0)
        a.setdefault("writers_per_chain", 0)
        a.setdefault("checkpoint", m["checkpoint"][0]["id"])
        if a["checkpoint"] not in cks:
            raise ExperimentError("arm %s: unknown checkpoint %r" % (a["id"], a["checkpoint"]))
        if a["readers"] < 0 or a["chains"] < 0 or a["writers_per_chain"] < 0:
            raise ExperimentError("arm %s: negative count" % a["id"])
        if a["chains"] > 0:
            if a["writers_per_chain"] < 1 or "writer_config" not in a:
                raise ExperimentError("arm %s: chains need writers_per_chain >= 1 and writer_config" % a["id"])
            a["writer_config"] = res(a["writer_config"], "arm %s writer_config" % a["id"])
        elif a["writers_per_chain"] or "writer_config" in a:
            raise ExperimentError("arm %s: writers_per_chain/writer_config without chains" % a["id"])
    for problem in note_method.call_problems(m):   # also refuses an arm that names a missing or malformed declaration
        raise ExperimentError(problem)
    ids = {a["id"]: a for a in m["arm"]}
    for a in m["arm"]:
        if "notebooks_from" in a and (a["chains"] or ids.get(a["notebooks_from"], {}).get("chains", 0) < 1):
            raise ExperimentError("arm %s: notebooks_from needs an arm with chains, and no chains of its own" % a["id"])
    return m, {"mpath": mpath, "msha": sha_bytes(raw), "game": gdir, "runs_dir": runs_dir}


class Exp:
    """A loaded experiment: the validated manifest (.m), its resolved paths (.p), its ID `<game>/<name>` and, under the workspace, its
    directory `<workspace>/experiments/<game>/<name>` (D14, D15). The workspace is read only when something needs it, so building a plan
    needs no database. `conn` (read-write) and `read_conn` (read-only) open on first use."""

    def __init__(self, m, p, workspace=None):
        self.m, self.p, self._ws = m, p, workspace
        self.game, self.name = os.path.basename(p["game"]), m["name"]
        if not ID.match(self.game):
            raise ExperimentError("game directory name %r is not a plain identifier" % self.game)
        self.id = "%s/%s" % (self.game, self.name)
        self.manifest_path, self.manifest_sha256 = p["mpath"], p["msha"]
        self._conn = self._read_conn = self._plan = None

    @property
    def workspace(self):
        return exp_db.workspace() if self._ws is None else self._ws

    @property
    def dir(self):
        return self.workspace / "experiments" / self.game / self.name

    @property
    def conn(self):
        if self._conn is None:
            self._conn = exp_db.connect(self.workspace)
        return self._conn

    @property
    def read_conn(self):
        if self._read_conn is None:
            self._read_conn = exp_db.connect(self.workspace, readonly=True)
        return self._read_conn

    def plan_rows(self):
        if self._plan is None:
            self._plan = build(self)
        return self._plan

    def close(self):
        for c in (self._conn, self._read_conn):
            if c is not None:
                c.close()
        self._conn = self._read_conn = None


def load(manifest, workspace=None):
    """The validated experiment for a manifest file. `workspace` defaults to GRUESIGHT_WORKSPACE, read when first needed."""
    m, p = _load(manifest)
    return Exp(m, p, workspace)


def _balanced(m):
    """Reader runs as (arm, j, chain) in balanced order (gates section 6): reader run k goes to the arm whose share k * n / N most exceeds
    what it has had (integer arithmetic; ties by a draw from Random(seed_order)); within an arm, chains in order of appearance, the chain
    id list re-permuted on each pass. Pure function of the manifest."""
    rng = random.Random(m["seed_order"])
    arms = [a for a in m["arm"] if a["readers"]]
    total = sum(a["readers"] for a in arms)
    seen = {a["id"]: 0 for a in arms}
    queue = {a["id"]: [] for a in arms}
    out = []
    for k in range(1, total + 1):
        deficit = {a["id"]: k * a["readers"] - seen[a["id"]] * total for a in arms}   # (k * share - seen) * total
        top = max(deficit.values())
        a = rng.choice([x for x in arms if deficit[x["id"]] == top])
        sa = next(x for x in m["arm"] if x["id"] == a.get("notebooks_from", a["id"]))
        c = None
        if sa["chains"]:
            if not queue[a["id"]]:
                queue[a["id"]] = rng.sample(range(1, sa["chains"] + 1), sa["chains"])
            c = queue[a["id"]].pop()
        out.append((a, seen[a["id"]], c))
        seen[a["id"]] += 1
    return out


def build(exp):
    """The plan rows. Deterministic for a given manifest and arm config files, and the same on any checkout: a row names its checkpoint
    by id, its config by a path relative to the manifest and its notebooks by name (D5(b)); no absolute path."""
    m, p = exp.m, exp.p
    mdir = os.path.dirname(p["mpath"])
    cks = {c["id"]: c for c in m["checkpoint"]}
    csha = {}
    for a in m["arm"]:
        csha[a["config"]] = norm_sha(a["config"])
        if a["chains"]:
            csha[a["writer_config"]] = norm_sha(a["writer_config"])

    def row(a, role, chain, seq, cfg, nb, nb_src):
        return {**{k: a.get(k, m.get(k)) for k in RUN_SETTINGS if k in a or k in m}, "arm": a["id"], "role": role, "chain": chain, "seq": seq, "checkpoint": a["checkpoint"], "cktick": cks[a["checkpoint"]]["tick"],
                "config": os.path.relpath(cfg, mdir), "config_sha256": csha[cfg], "nb": nb, "nb_src": nb_src, "manifest_sha256": p["msha"],
                "step_budget": a.get("step_budget", m.get("step_budget"))}

    rows = []
    for a in m["arm"]:
        for c in range(1, a["chains"] + 1):
            for w in range(1, a["writers_per_chain"] + 1):
                rows.append(row(a, "writer", c, w, a["writer_config"], "%s-c%d.jsonl" % (a["id"], c), None))
    if m.get("order", "shuffled") == "balanced":
        readers = _balanced(m)
    else:
        readers = [(a, j, None) for a in m["arm"] for j in range(a["readers"])]
        random.Random(m["seed_order"]).shuffle(readers)
    for a, j, c in readers:
        sa = next(x for x in m["arm"] if x["id"] == a.get("notebooks_from", a["id"]))   # the arm whose chain notebooks it reads
        if c is None:
            c = j % sa["chains"] + 1 if sa["chains"] else None
        rows.append(row(a, "reader", c, 0, a["config"], "%s-r%d.jsonl" % (a["id"], j + 1), "%s-c%d.jsonl" % (sa["id"], c) if c else None))
    for i, r in enumerate(rows, 1):
        r["idx"] = i
    return rows


def abs_rows(exp):
    """The plan rows with absolute paths (ckrun, config, nb, nb_src) for relay.sh; computed in memory, never hashed, stored or written."""
    p = exp.p
    mdir, edir = os.path.dirname(p["mpath"]), str(exp.dir)
    nbdir = os.path.join(edir, "notebooks")
    cks = {c["id"]: c for c in exp.m["checkpoint"]}
    out = []
    for r in exp.plan_rows():
        a = dict(r, ckrun=cks[r["checkpoint"]]["run"], config=os.path.normpath(os.path.join(mdir, r["config"])))
        a["nb"] = confine(os.path.join(nbdir, r["nb"]), [edir], "notebook")
        a["nb_src"] = r["nb_src"] and confine(os.path.join(nbdir, r["nb_src"]), [edir], "chain notebook")
        out.append(a)
    return out


def env(manifest):
    exp = load(manifest)
    m, p = exp.m, exp.p
    g = m["guards"]
    rc = g.get("reflect_ceiling_usd")   # a number, or "" (absent or an unresolved string such as "3x pilot median": relay.sh refuses it unless RELAY_PILOT=1)
    if isinstance(rc, NUM) and rc <= 0:
        raise ExperimentError("reflect_ceiling_usd must be > 0")
    wc = g.get("writer_ceiling_usd")
    if wc is not None and wc <= 0:
        raise ExperimentError("writer_ceiling_usd must be > 0")
    v = {"S_WCEIL": wc if wc is not None else "", "S_RCEIL": rc if isinstance(rc, NUM) else "", "S_RCEIL_RAW": rc if rc is not None else "", "S_PLAN_N": len(exp.plan_rows()),
         "S_NAME": m["name"], "S_EXP": str(exp.dir), "S_GAME": p["game"], "S_SEED": m["seed_order"], "S_MSHA": p["msha"],
         "S_PIN": m["binary_pin"], "S_CAP": m["cap_usd"] * m.get("stop_at", 0.8), "S_CEIL": g["session_ceiling_usd"], "S_MODEL": g["model"], "S_WMODEL": g.get("writer_model", g["model"])}
    return "".join("%s=%s\n" % (k, shlex.quote(str(x))) for k, x in v.items())


def tsv(rows):
    """Tab-separated lines for relay.sh from abs_rows(exp)."""
    f = lambda x: "-" if x in (None, "") else str(x)
    return "".join("\t".join(f(r[k]) for k in ("idx", "arm", "role", "chain", "seq", "ckrun", "cktick", "config", "config_sha256", "nb", "nb_src")) + "\n"
                   for r in rows)


def _test():
    import tempfile, shutil
    T = os.path.realpath(tempfile.mkdtemp())
    try:
        G = T + "/game"
        os.makedirs(G + "/runs/ck")
        open(G + "/gruesight.toml", "w").write('adapter = ["x"]\n')
        os.makedirs(T + "/st/arms")
        for n, body in (("read", 'preset = "read"\n'), ("learn", 'preset = "learn"\n')):
            open(T + "/st/arms/%s.toml" % n, "w").write(body)
        M = T + "/st/experiment.toml"
        base = ('name = "t1"\ngame = "../game"\nbinary_pin = "abc"\ncap_usd = 2.0\nseed_order = 7\n[guards]\nsession_ceiling_usd = 0.2\nmodel = "haiku"\n'
                '[[checkpoint]]\nid = "L"\nrun = "%s/runs/ck"\ntick = 5\n'
                '[[arm]]\nid = "none"\nconfig = "arms/read.toml"\nreaders = 3\n'
                '[[arm]]\nid = "ref"\nconfig = "arms/read.toml"\nreaders = 4\nchains = 2\nwriters_per_chain = 2\nwriter_config = "arms/learn.toml"\n') % G
        w = lambda s: open(M, "w").write(s)
        w(base)
        ex = load(M)
        p, rows = ex.p, abs_rows(ex)
        assert not os.path.exists(T + "/st/plan.jsonl")
        assert [(r["role"], r["arm"], r["chain"], r["seq"]) for r in rows[:4]] == [("writer", "ref", 1, 1), ("writer", "ref", 1, 2), ("writer", "ref", 2, 1), ("writer", "ref", 2, 2)]
        assert [r["idx"] for r in rows] == list(range(1, 12)) and all(r["role"] == "reader" for r in rows[4:])
        assert sorted(r["arm"] for r in rows[4:]) == ["none"] * 3 + ["ref"] * 4
        assert len({r["nb"] for r in rows[:4]}) == 2 and rows[0]["nb"] == rows[1]["nb"] and rows[0]["nb"].endswith("/notebooks/ref-c1.jsonl")
        for r in rows[4:]:
            assert (r["nb_src"] is None) == (r["arm"] == "none") and r["nb"] not in {x["nb"] for x in rows[:4]}
            if r["nb_src"]:
                assert r["nb_src"].endswith("ref-c%d.jsonl" % r["chain"])
        assert len({r["nb"] for r in rows[4:]}) == 7
        assert {r["config_sha256"] for r in rows[:4]} == {norm_sha(T + "/st/arms/learn.toml")} and {r["config_sha256"] for r in rows[4:]} == {norm_sha(T + "/st/arms/read.toml")}
        assert all(r["manifest_sha256"] == sha_bytes(open(M, "rb").read()) for r in rows)
        first = tsv(abs_rows(load(M)))
        assert tsv(abs_rows(load(M))) == first, "deterministic"
        # the normalized sha ignores formatting
        open(T + "/a.toml", "w").write('x = 1\n[t]\na = "b"\n')
        open(T + "/b.toml", "w").write('# c\n[t]\n a="b"\n\n[z]\n')
        open(T + "/c.toml", "w").write('#c\nx=1\n\n[t]\n  a = "b"\n')
        assert norm_sha(T + "/a.toml") == norm_sha(T + "/c.toml") != norm_sha(T + "/b.toml")
        assert len(first.splitlines()) == 11 and first.splitlines()[0].count("\t") == 10

        def bad(s, frag):
            w(s)
            try:
                build(load(M))
            except ExperimentError as e:
                assert frag in str(e), (frag, str(e))
            else:
                raise AssertionError("accepted: " + frag)
        bad(base.replace("seed_order = 7", "seed_order = 7\nbogus = 1"), "unknown key")
        bad(base.replace('model = "haiku"', 'model = "haiku"\nx = 1'), "unknown key")
        bad(base.replace("readers = 3", "readers = 3\nwriter_config = \"arms/learn.toml\""), "without chains")
        bad(base.replace("seed_order = 7\n", ""), "missing key")
        bad(base.replace("readers = 3", 'readers = 3\nrecognition = true'), "unknown key")   # a key nothing reads is refused, not ignored
        ev = lambda s: dict(l.split("=", 1) for l in (w(s), env(M))[1].splitlines())
        assert ev(base)["S_WCEIL"] == "''" and ev(base.replace("model =", "writer_ceiling_usd = 0.0045\nmodel ="))["S_WCEIL"] == "0.0045"
        assert ev(base)["S_RCEIL"] == "''" and ev(base)["S_PLAN_N"] == "11", "absent reflect ceiling: unresolved"
        assert ev(base.replace("model =", 'reflect_ceiling_usd = "3x pilot median"\nmodel ='))["S_RCEIL"] == "''"
        assert ev(base.replace("model =", "reflect_ceiling_usd = 0.15\nmodel ="))["S_RCEIL"] == "0.15"
        w(base)
        bad(base.replace("cap_usd = 2.0", 'cap_usd = "2"'), "wrong type")
        bad(base.replace('config = "arms/read.toml"\nreaders = 3', 'config = "/etc/hosts"\nreaders = 3'), "outside")      # absolute escape
        bad(base.replace('config = "arms/read.toml"\nreaders = 3', 'config = "../../../../etc/hosts"\nreaders = 3'), "outside")  # .. escape
        os.symlink("/etc", T + "/st/arms/link")
        bad(base.replace('config = "arms/read.toml"\nreaders = 3', 'config = "arms/link/hosts"\nreaders = 3'), "outside")   # symlink escape
        bad(base.replace('run = "%s/runs/ck"' % G, 'run = "/tmp"'), "outside")
        w(base.replace('config = "arms/read.toml"\nreaders = 3', 'config = "arms/../arms/read.toml"\nreaders = 3'))
        build(load(M))   # a `..` that stays inside the roots is fine
        # a transfer arm reads another arm's chain notebooks
        tx = base + '[[arm]]\nid = "ref-t"\nconfig = "arms/read.toml"\nreaders = 5\nnotebooks_from = "ref"\n'
        w(tx)
        rs = [r for r in abs_rows(load(M)) if r["arm"] == "ref-t"]
        assert len(rs) == 5 and sorted(r["chain"] for r in rs) == [1, 1, 1, 2, 2] and all(r["nb_src"].endswith("/ref-c%d.jsonl" % r["chain"]) for r in rs)
        assert not [r for r in abs_rows(load(M)) if r["arm"] == "ref-t" and r["role"] == "writer"]
        bad(base + '[[arm]]\nid = "t2"\nconfig = "arms/read.toml"\nreaders = 1\nnotebooks_from = "none"\n', "notebooks_from")
        bad(tx.replace('nbooks', 'x') .replace('notebooks_from = "ref"', 'notebooks_from = "nope"'), "notebooks_from")
        print("experiment: ok")
    finally:
        shutil.rmtree(T, ignore_errors=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if a == ["--test"]:
            _test()
        elif a == ["init"]:
            exp_db.init_db(exp_db.workspace())
        elif len(a) == 2 and a[0] == "env":
            sys.stdout.write(env(a[1]))
        elif len(a) == 2 and a[0] == "plan":
            exp = load(a[1])   # prints the plan; writes nothing
            problems = note_method.plan_problems(exp.m)
            if problems:
                raise ExperimentError("\n".join(problems))
            sys.stdout.write("".join(exp_ledger.canon(r) for r in exp.plan_rows()))
        elif len(a) == 2 and a[0] == "export":
            import exp_export
            exp = load(a[1])
            path, sha = exp_export.write_records(exp)
            print("%s\n%s" % (path, sha))
        elif len(a) == 2 and a[0] == "base-rate":
            import exp_export
            exp = load(a[1])
            data, _ = exp_export.base_rate_bytes(exp)
            path = exp_export.atomic_write(os.path.dirname(exp.manifest_path), "base-rate.json", data)
            print("%s\n%s" % (path, hashlib.sha256(data).hexdigest()))
        elif len(a) == 2 and a[0] == "verify":
            exp = load(a[1])
            v = exp_verify.verify(exp, exp_ledger.snapshot_state(exp), exp_runstore.resolve_bin(exp))
            print(json.dumps(v.to_dict(), indent=1, sort_keys=True))
            sys.exit(0 if v.complete else 1)
        elif len(a) in (2, 3) and a[0] == "finish" and a[2:] in ([], ["--no-seal"]):
            import exp_finish
            exp = load(a[1])
            obj = exp_finish.finish(exp, seal=not a[2:])
            print("finish: %s%s" % (obj["state"], "" if obj["sealed"] else " (not sealed)"))
            sys.exit(0 if obj["state"] in exp_finish.SEALABLE else exp_finish.NOT_SEALED_EXIT)
        elif len(a) == 4 and a[0] == "unseal" and a[2] == "--reason":
            import exp_finish
            exp = load(a[1])
            exp_finish.unseal(exp, a[3])
        elif len(a) == 2 and a[0] == "freeze":
            import exp_gates
            exp = load(a[1])
            _, sha = exp_gates.freeze(exp, exp_runstore.resolve_bin(exp))
            print("%s\n%s" % (exp_ledger.freeze_path(exp), sha))
        elif len(a) in (2, 3) and a[0] == "rehearse" and a[2:] in ([], ["--keep"]):
            exp = load(a[1])
            rec = exp_rehearsal.rehearse(exp, exp_runstore.resolve_bin(exp), keep=bool(a[2:]))
            exp_rehearsal.write_record(exp, rec)
            print(exp_rehearsal.text(rec))
            if a[2:]:
                print("scratch workspace kept at %s" % exp_rehearsal.last_scratch)
            sys.exit(0 if rec["passed"] else 1)
        elif len(a) == 5 and a[0] == "plumbing" and a[2] == "--from":
            exp_rehearsal.write_plumbing(load(a[1]), a[3], a[4], load)
        elif len(a) == 2 and a[0] == "gate":
            import exp_gates
            exp = load(a[1])
            reasons = exp_gates.gate(exp, exp_runstore.resolve_bin(exp))
            for r in reasons:
                print("gate: %s" % r, file=sys.stderr)
            sys.exit(exp_gates.REFUSED_EXIT if reasons else 0)
        elif len(a) == 2 and a[0] == "tsv":
            sys.stdout.write(tsv(abs_rows(load(a[1]))))
        elif len(a) == 2 and a[0] == "start":
            exp = load(a[1])
            start(exp)
        elif len(a) == 2 and a[0] == "row":
            try:
                given = json.loads(sys.stdin.read())
            except ValueError as e:
                raise ExperimentError("stdin is not JSON: %s" % e)
            exp = load(a[1])
            print(exp_ledger.canon(exp_row.add_row(exp, given, exp_runstore.resolve_bin(exp))), end="")
        else:
            print(__doc__, file=sys.stderr)
            sys.exit(2)
    except ExperimentError as e:
        print("experiment: %s" % e, file=sys.stderr)
        sys.exit(2)
