#!/usr/bin/env python3
"""Small helpers for relay.sh (stdlib only; keeps the JSON and number handling out of bash).
usage: relay_lib.py <cmd> args
  now                          unix seconds, float
  rand                         8 hex chars
  sha FILE                     sha256 of a file
  endtick MANIFEST RUN_ID      the played ticks of a closed run, from `run-counts` (binary: $GRUESIGHT_BIN, else <experiment dir>/bin/gruesight)
  rows MANIFEST                the experiment's ledger rows, one canonical JSON line each
  nbcount FILE                 non-empty lines of a notebook (0 when missing)
  total MANIFEST               cost + note_cost + probe_cost over the experiment's ledger rows and its rejected.jsonl lines; exits 1 when a row or a
                               rejected line has no numeric cost (or a note or probe that ran has none): spend unknown, fail closed
  state MANIFEST ARM [IDX]     "idx run_id ticks stop" of ARM's last ledger row (or the row with idx IDX); "0 - 0 0" when none; stop=1 only when
                               that row's status is INVALID_replay or INVALID_adapter (other statuses continue the chain)
  modelcheck FILE WANT CONNECTOR [strict]   exit 1 when the result JSON FILE lists a model that does not match WANT (cycle_status.model_matches: a substring for claude-cli, normalised equality for the others; strict: also when it lists none)
  cost FILE                    total_cost_usd of a claude JSON file, or "null"
  models FILE                  the models of a claude JSON file, comma-joined
  jget FILE KEY                a top-level key of a JSON file ("" when missing or unreadable)
  redact FILE PATH...          FILE's text with each PATH (longest first) replaced by <path>
  reflection RESULT OUT        the note text of a writer reply (RESULT = a claude JSON file): the text after a line `reflection:`, else the whole
                               reply, cut to 100 words; written to OUT; prints "true" when it was cut, else "false" (OUT empty = nothing usable)
  row MANIFEST KEY=VAL...      insert one ledger row through experiment.py's layer and print it. Keys (each has one declared type, see ROW_ARGS):
                               plan_idx idx run_id run arm ingest_rc replay_rc player ... Status and costs come from cycle_status.row over the run
                               directory; the plan fields and the counts are derived by the layer, so they are not keys
  methods MANIFEST ARM         "note_method probe" ids the arm names ("-" for none), for relay.sh
  after MANIFEST ARM note|probe RUN NB SESSION_JSON   run the arm's note method (or probe) on the closed RUN (note_method.run_after: the harness
                               makes the model calls, writes and counts the notes, reads cost and models) and print its ledger fields as one JSON object
  tracecheck MANIFEST ARM RUN  the trace check of a closed RUN (trace_check.py): writes <run>/cycle/trace-check.json, says each problem on stderr; exits 1 when there is one
  errorof RESULT_JSON          what the player's client said went wrong (": <first 200 characters>"), nothing when it reports no error
  sessionof RESULT_JSON        the player's own session id in its result JSON (cycle/claude.json); nothing when it gives none
  setting RUN write            the run header's memory.write ("" when the header has no memory field); `read` likewise; `lexicon` = its file ("" when none)
  player MANIFEST ARM          shell assignments of the arm's resolved player (experiment.player_of) for relay.sh: P_CONNECTOR P_MODEL P_PROVIDER P_BASEURL P_ALLOWPAID P_WALL P_PTRANSPORT
                               (the prompt's --transport: mcp or api) P_LAUNCHER (absolute) P_KEYENV (the variable the relay passes through by name, or empty)
  launchersha MANIFEST         the experiment's launcher_sha256: dirsha of players/claude-mcp for a claude-only manifest, else the sha over the sorted `folder NUL dirsha NUL` lines of every pinned player folder
  runconfig MANIFEST IDX CFG OUT   write OUT = the plan row IDX's arm config CFG plus the `[store]` table the row asks for (step_budget, turn_cap, transport (mcp, or tool_loop for a tool-loop arm), and
                               the row's goal, goal_text, lose, tick_budget, budget_shown, claims_told, note_limit, step_deadline_secs, rebuild_secs, continue_until_budget, max_resumes, told_placement, why, history_steps when it has them); prints "step_budget turn_cap". A CFG with its own [store] is refused
  dirsha DIR                   sha256 of a sorted walk of DIR: each file's relative path and bytes (the launcher pin: players/claude-mcp)
  shas FILE...                 sha256 of the files' bytes, concatenated in order
  slot MANIFEST ARM CHAIN SEQ TRY   "orig_idx orig_ok repl_idx repl_ok" of a writer slot ("-" when none; ok = not note_ok:false)
  chainended MANIFEST ARM CHAIN TRY 1 when a slot of that chain try failed twice (the original and its one replacement), else 0
  hastry MANIFEST ARM CHAIN TRY     1 when the ledger has a writer row of that chain try
  nextidx MANIFEST             max(plan size, the ledger's idx values) + 1
  lock FILE RELAY_PID          take an exclusive flock on FILE, write RELAY_PID into it, print "locked <holder pid>" (or "refused: ..." when a live relay holds it) and stay until RELAY_PID is gone
                               (relay.sh runs it for its whole life: one relay per experiment)
  rejcount MANIFEST            the number of lines in the experiment's rejected.jsonl (the relay compares it before and after `row`)
  lost MANIFEST KEY=VAL...     (prints "has-row" and writes nothing when the run id already has a ledger row or a rejected line) put a session whose row was never written on the books: one line in rejected.jsonl through exp_ledger.reject, the layer's own reject path (never
                               an append from the shell). Keys: plan_idx idx run_id run why. The cost is the child's total_cost_usd from <run>/cycle/claude.json and, when the note method or
                               the probe made calls, theirs from the harness's call log (note_method.logged_cost); anything that cannot be read leaves the cost out, which makes `total` fail closed
  leftover MANIFEST DIR        what a run directory left behind by a relay of this experiment is: `skip` (not this experiment's session), `recorded` (a ledger row or a rejected line
                               holds its run id), `unlaunched PLAN_IDX IDX RUN_ID` (the relay was cut short before it launched the child: nothing was spent) or `lost PLAN_IDX IDX RUN_ID`
                               (the child was launched and nothing holds the session: its spend must be put on the books)
Every ledger command needs an experiment manifest (relay.sh --experiment); without one it says so and exits 2.
  trustcheck DIR               exit 0 when DIR's git root is trusted in ~/.claude.json (project allow rules apply in `claude -p` only then)
"""
import hashlib, json, os, re, secrets, shlex, sys, time, tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cycle_status, exp_gates, exp_ledger, exp_row, exp_runstore, experiment, note_method, trace_check
from exp_db import ExperimentError


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# The config's path-valued keys, as (table, key): the binary resolves them against the folder of the config file it is handed (src/settings.rs LoadedConfig.dir), but the relay hands it
# a copy in its scratch folder. So the copy names them by absolute path, resolved from the ORIGINAL config's folder; the binary still confines them as before.
CONFIG_PATH_KEYS = (("lexicon", "file"), ("memory", "notebook"))


def anchor_paths(text, cfgdir, what):
    cfg = tomllib.loads(text)
    want = tomllib.loads(text)
    for tbl, key in CONFIG_PATH_KEYS:
        v = (cfg.get(tbl) or {}).get(key)
        if not isinstance(v, str) or os.path.isabs(v):
            continue
        lit = [x for x in (json.dumps(v), "'%s'" % v) if text.count(x) == 1]
        if len(lit) != 1:
            raise ExperimentError("%s: cannot rewrite %s.%s = %r for the run's copy (write it once, as a plain quoted string)" % (what, tbl, key, v))
        abs_ = os.path.normpath(os.path.join(cfgdir, v))
        text = text.replace(lit[0], json.dumps(abs_))
        want[tbl][key] = abs_
    if tomllib.loads(text) != want:
        raise ExperimentError("%s: rewriting its relative paths changed more than the paths" % what)
    return text


def dirsha(root):
    h, root, found = hashlib.sha256(), os.path.realpath(root), []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in ("__pycache__", ".pytest_cache")]
        found += [os.path.join(dp, f) for f in fn if f != ".DS_Store"]
    for p in sorted(found, key=lambda p: os.path.relpath(p, root).replace(os.sep, "/")):   # sorted by relative path
        h.update(os.path.relpath(p, root).replace(os.sep, "/").encode() + b"\0" + open(p, "rb").read() + b"\0")
    return h.hexdigest()


def lines(p):
    try:
        return [json.loads(l) for l in open(p) if l.strip()]
    except OSError:
        return []


# `row` arguments and their one declared type each (s str, i int, f number, b bool; a trailing ? also takes the word null)
CHILD_FIELDS = ("tokens_in", "tokens_out")   # read from the child's result JSON by `row_for` (the harness stamps the player fields itself: exp_row.PLAYER_FIELDS)
ROW_ARGS = {"plan_idx": "i", "idx": "i", "run_id": "s?", "run": "s", "arm": "s", "ingest_rc": "i", "replay_rc": "i", "trace_rc": "i", "player": "s",
            "binary_sha256": "s", "launcher_sha256": "s", "wall_start": "s", "wall_end": "s", "leak_hits": "i", "chain_try": "i", "replaces": "i",
            "nb_name": "s", "nb_pre": "s", "surface_sha256": "s", "prompt_sha256": "s",
            "run_config_sha256": "s",   # the sha of the exact config file handed to the binary (`runconfig`'s OUT)
            "note_fields": "j", "probe_fields": "j"}   # j: a JSON object (the ledger fields note_method.run_after returned)


def typed(key, text):
    kind = ROW_ARGS.get(key)
    if kind is None:
        raise ExperimentError("row: unknown key %r" % key)
    if text == "null" and kind.endswith("?"):
        return None
    try:
        return {"s": str, "i": int, "f": float, "b": {"true": True, "false": False}.__getitem__, "j": json.loads}[kind[0]](text)
    except (ValueError, KeyError):
        raise ExperimentError("row: %s=%r is not a %s" % (key, text, {"s": "string", "i": "integer", "f": "number", "b": "true or false", "j": "JSON"}[kind[0]])) from None


def row_for(kv, g, exp):
    """Fill `g` with the values the relay knows, as the typed object `experiment.py row` takes. Status and costs come from cycle_status.row.
    `g` is filled as it goes, so a failure part-way leaves what is known (the cost, once it is) for the rejected line."""
    st = cycle_status.row(kv["run"], kv["arm"], str(kv["plan_idx"]), kv["ingest_rc"], kv["replay_rc"], kv["player"], connector=experiment.player_of(exp, kv["arm"])["connector"])
    if st["status"] == "ok" and kv.get("leak_hits") not in (None, 0):   # a leak in a disguised arm invalidates the session; never a rerun
        st["status"] = "INVALID_leak"
    if st["status"] == "ok" and kv.get("trace_rc") != 0:   # the player used something other than the game's tools, or there is no trace to tell (trace_check.py)
        st["status"] = "INVALID_trace"
    g.update({k: kv[k] for k in ("plan_idx", "idx", "run_id", "binary_sha256", "launcher_sha256", "surface_sha256", "prompt_sha256", "run_config_sha256", "wall_start", "wall_end", "leak_hits", "chain_try", "replaces") if kv.get(k) is not None})
    # `model` is what the child's result says ran (every model in its modelUsage, joined by commas), not the model the relay asked for: `player` is only what the status is judged against. A result
    # with no readable model gives None and the status `unknown_model`, which the relay aborts on (exit 3).
    g.update(status=st["status"], cost=st["cost"], model=",".join(st["models"]) or None)
    child = cycle_status.claude_json(kv["run"]) or {}   # what only the child says: tokens (summed over its modelUsage), and whether its cost is complete
    if child.get("cost_reported") is True:
        g["cost_reported"] = True
    usage = [u for u in (child.get("modelUsage") or {}).values() if isinstance(u, dict)] if isinstance(child.get("modelUsage"), dict) else []
    for k, name in (("tokens_in", "inputTokens"), ("tokens_out", "outputTokens")):
        n = [u[name] for u in usage if type(u.get(name)) is int]
        if n:
            g[k] = sum(n)
    for k in ("note_fields", "probe_fields"):   # what note_method.run_after returned: the harness's fields, the same for every method
        if isinstance(kv.get(k), dict):
            g.update(kv[k])
    if kv.get("nb_pre"):   # the notebook this session started with: its name, the try, how many entries and the sha of those bytes
        g["nb_read"] = {"name": kv["nb_name"], "chain_try": kv.get("chain_try", 1), "entries": len(lines(kv["nb_pre"])),
                        "sha256": hashlib.sha256(open(kv["nb_pre"], "rb").read()).hexdigest()}


def ledger_rows(exp):
    return exp_ledger.rows(exp)


def writer_rows(exp, arm, chain, try_):
    return [x for x in ledger_rows(exp) if x.get("arm") == arm and x.get("role") == "writer" and x.get("chain") == chain and (x.get("chain_try") or 1) == try_]


def ledger_exp(manifest):
    """The loaded experiment of a manifest path. Every ledger command needs one: there is no other ledger."""
    if not manifest or not os.path.isfile(manifest):
        raise ExperimentError("the ledger commands need an experiment manifest (relay.sh --experiment MANIFEST); got %r" % manifest)
    return experiment.load(manifest)


def main(a):
    try:
        return run(a)
    except ExperimentError as e:
        print("relay_lib: %s" % e, file=sys.stderr)
        return 1 if a[0] == "total" else 2


def run(a):
    c, r = a[0], a[1:]
    if c == "now":
        print(time.time())
    elif c == "rand":
        print(secrets.token_hex(4))
    elif c == "sha":
        print(hashlib.sha256(open(r[0], "rb").read()).hexdigest())
    elif c == "endtick":
        exp = ledger_exp(r[0])
        print(exp_runstore.run_counts(exp_runstore.resolve_bin(exp), r[1], workspace=exp.workspace)["ticks"])
    elif c == "rows":   # the ledger's rows, one canonical JSON line each (for tests and a look at an experiment)
        sys.stdout.write("".join(exp_ledger.canon(x) for x in ledger_rows(ledger_exp(r[0]))))
    elif c == "nbcount":
        print(len(lines(r[0])))
    elif c == "total":
        print(exp_ledger.spend(ledger_exp(r[0])))
    elif c == "state":
        rows = [x for x in ledger_rows(ledger_exp(r[0])) if x.get("arm") == r[1]]
        if len(r) > 2:
            rows = [x for x in rows if x.get("idx") == int(r[2])]
        x = rows[-1] if rows else None
        print("%d %s %d %d" % (x["idx"], x.get("run_id") or "-", x.get("ticks") or 0, x["status"] in ("INVALID_replay", "INVALID_adapter")) if x else "0 - 0 0")
    elif c == "modelcheck":
        ms = cycle_status.models_of(r[0])
        return int(not all(cycle_status.model_matches(r[1], m, r[2]) for m in ms) or (len(r) > 3 and not ms))
    elif c == "cost":
        t = cycle_status.total_of(r[0])
        print("null" if t is None else t)
    elif c == "models":
        print(",".join(cycle_status.models_of(r[0])))
    elif c == "jget":
        try:
            v = json.load(open(r[0])).get(r[1])
        except (OSError, ValueError, AttributeError):
            v = None
        print("" if v is None else json.dumps(v) if isinstance(v, (bool, list, dict)) else v)
    elif c == "redact":
        t = open(r[0]).read()
        for x in sorted(r[1:], key=len, reverse=True):
            t = t.replace(x, "<path>")
        print(t, end="")
    elif c == "methods":
        arm = next((a for a in ledger_exp(r[0]).m["arm"] if a["id"] == r[1]), {})
        print(arm.get("note_method", "-"), arm.get("probe", "-"))
    elif c == "after":
        exp = ledger_exp(r[0])
        arm = next((a for a in exp.m["arm"] if a["id"] == r[1]), {})
        kind, run, player = r[2], r[3], experiment.player_of(exp, r[1])
        mid = arm.get({"note": "note_method", "probe": "probe"}[kind])
        if not mid:
            raise ExperimentError("arm %s names no %s" % (r[1], kind))
        launcher = [os.environ["RELAY_CHILD"]] if os.environ.get("RELAY_CHILD") else [str(note_method.REPO_ROOT / player["launcher"])]
        bin = exp_runstore.resolve_bin(exp)
        env = {"GRUESIGHT_BIN": bin, "GRUESIGHT_ROLE": "reflect", "GRUESIGHT_RUN": run, "GRUESIGHT_GAME": exp.p["game"], "GRUESIGHT_NOTEBOOK": r[4],
               "GRUESIGHT_WORKSPACE": str(exp.workspace)}
        env.update({k: v for k, v in os.environ.items() if note_method.is_telemetry(k)})   # the relay's collector records these calls too
        print(json.dumps(note_method.run_after(note_method.decl_path(kind, mid), exp_runstore.checkpoint_run_id(run), r[4], exp, bin=bin, run_dir=run, launcher=launcher,
                                               session_json=r[5], launcher_env=env, player=player), sort_keys=True))
    elif c == "tracecheck":
        exp, run = ledger_exp(r[0]), r[2]
        rid = exp_runstore.checkpoint_run_id(run)
        steps = exp_runstore.run_counts(exp_runstore.resolve_bin(exp), rid, workspace=exp.workspace)["steps"]
        connector = experiment.player_of(exp, r[1])["connector"]
        launched = {} if connector == "claude-cli" and os.environ.get("RELAY_NO_OTEL") else {kind: note_method.launched_calls(exp, rid, kind) for kind in ("note", "probe")}
        out = trace_check.check(run, connector, steps, launched)
        with open(os.path.join(run, "cycle", "trace-check.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(out, indent=1) + "\n")
        for p in out["problems"]:
            print("relay: TRACE CHECK: %s" % p, file=sys.stderr)
        return 0 if out["ok"] else 1
    elif c == "errorof":
        j = cycle_status.claude_json(r[0]) or {}
        print(": " + " ".join(str(j.get("result") or "").split())[:200] if j.get("is_error") and j.get("result") else "")
    elif c == "sessionof":
        print((cycle_status.claude_json(r[0]) or {}).get("session_id") or "")
    elif c == "runconfig":
        exp = ledger_exp(r[0])
        row = next((x for x in exp.plan_rows() if x["idx"] == int(r[1])), None)
        if row is None:
            raise ExperimentError("no plan row %s" % r[1])
        text = open(r[2], encoding="utf-8").read()
        text = anchor_paths(text, os.path.dirname(os.path.abspath(r[2])), r[2])
        if "store" in tomllib.loads(text):
            raise ExperimentError("%s has a [store] table: the relay writes it from the manifest (goal, goal_text, lose, tick_budget, step_budget, turn_cap, budget_shown, claims_told, note_limit, step_deadline_secs, rebuild_secs, continue_until_budget, max_resumes, told_placement, why, history_steps)" % r[2])
        sb = row.get("step_budget")
        if not isinstance(sb, int) or sb < 1:
            raise ExperimentError("plan row %s has no step_budget: the harness enforces the step budget, so the manifest (or the arm) must set one" % r[1])
        cap = row.get("turn_cap", 3 * sb)
        store = ["step_budget = %d" % sb, "turn_cap = %d" % cap, "transport = %s" % json.dumps(experiment.player_of(exp, row["arm"])["transport"])]
        for k in ("goal", "goal_text", "lose", "budget_shown"):
            if k in row:
                store.append("%s = %s" % (k, json.dumps(row[k])))
        if "claims_told" in row:
            store.append("claims_told = %s" % ("true" if row["claims_told"] else "false"))
        if "told_placement" in row:
            store.append("told_placement = %s" % json.dumps(row["told_placement"]))
        for k in ("continue_until_budget", "why"):
            if k in row:
                store.append("%s = %s" % (k, "true" if row[k] else "false"))
        for k in ("tick_budget", "note_limit", "step_deadline_secs", "rebuild_secs", "max_resumes", "history_steps"):   # integers; the daemon reads the last two from the run's config copy (src/settings.rs daemon_timing)
            if k in row:
                store.append("%s = %d" % (k, row[k]))
        with open(r[3], "w", encoding="utf-8") as f:
            f.write(text.rstrip("\n") + "\n\n[store]\n" + "\n".join(store) + "\n")
        print(sb, cap)
    elif c == "dirsha":   # the launcher pin: sha256 over a sorted walk of DIR, each file as its relative path, a NUL, its bytes, a NUL
        print(dirsha(r[0]))
    elif c == "launchersha":
        shas = {d: dirsha(os.path.join(exp_gates.REPO_ROOT, d)) for what, d in exp_gates.pinned_dirs(ledger_exp(r[0])) if what == "player"}
        print(next(iter(shas.values())) if len(shas) == 1 else hashlib.sha256("".join("%s\0%s\0" % kv for kv in sorted(shas.items())).encode()).hexdigest())
    elif c == "player":
        p = experiment.player_of(ledger_exp(r[0]), r[1])
        v = {"P_CONNECTOR": p["connector"], "P_MODEL": p["model"], "P_PROVIDER": p["provider"], "P_BASEURL": p["base_url"] or "", "P_MAXTOKENS": p["max_tokens"] or "", "P_ALLOWPAID": "1" if p["allow_paid"] else "",
             "P_WALL": p["wall_secs"] or "", "P_PTRANSPORT": "api" if p["transport"] == "tool_loop" else "mcp", "P_LAUNCHER": os.path.join(exp_gates.REPO_ROOT, p["launcher"]),
             "P_KEYENV": p["key_env"] or ""}
        sys.stdout.write("".join("%s=%s\n" % (k, shlex.quote(str(x))) for k, x in v.items()))
    elif c == "setting":
        try:
            h = json.loads(open(os.path.join(r[0], "trace.jsonl")).readline())
        except (OSError, ValueError):
            h = {}
        m = h.get("memory") if isinstance(h, dict) else None
        v = m.get(r[1]) if isinstance(m, dict) else None
        if r[1] == "window":
            v = h.get("experience_window") if isinstance(h, dict) else None
        if r[1] == "lexicon":
            v = (h.get("lexicon") or {}).get("file") if isinstance(h, dict) and isinstance(h.get("lexicon"), dict) else None
        print(v if isinstance(v, str) else "")
    elif c == "shas":
        print(hashlib.sha256(b"".join(open(p, "rb").read() for p in r)).hexdigest())
    elif c in ("slot", "chainended", "hastry"):
        rows = writer_rows(ledger_exp(r[0]), r[1], int(r[2]), int(r[-1]))
        if c == "hastry":
            print(int(bool(rows)))
            return 0
        ok = lambda x: x.get("note_ok") is not False
        ids = {x["idx"] for x in rows}   # a row of this try is a replacement only when it replaces a row of this same try; a second try's first row replaces a first-try row
        orig = {x["seq"]: x for x in rows if x.get("replaces") not in ids}
        repl = {x["replaces"]: x for x in rows if x.get("replaces") in ids}
        if c == "slot":
            o = orig.get(int(r[3]))
            p = repl.get(o["idx"]) if o else None
            f = lambda x: "-" if x is None else x["idx"]
            g = lambda x: "-" if x is None else str(ok(x)).lower()
            print(f(o), g(o), f(p), g(p))
        else:
            print(int(any(not ok(o) and repl.get(o["idx"]) is not None and not ok(repl[o["idx"]]) for o in orig.values())))
    elif c == "nextidx":
        exp = ledger_exp(r[0])
        print(max([len(exp.plan_rows())] + [x["idx"] for x in ledger_rows(exp)]) + 1)
    elif c == "trustcheck":
        import subprocess
        try:
            top = subprocess.run(["git", "-C", r[0], "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True).stdout.strip()
            p = json.load(open(os.path.expanduser("~/.claude.json"))).get("projects", {})
        except (OSError, ValueError, subprocess.CalledProcessError):
            return 1
        return int(not (isinstance(p, dict) and (p.get(top) or {}).get("hasTrustDialogAccepted") is True))
    elif c == "rejcount":
        print(exp_ledger._rejected_count(ledger_exp(r[0])))
    elif c == "lost":
        exp = ledger_exp(r[0])
        kv = dict(x.split("=", 1) for x in r[1:])
        run, rid = kv["run"], kv["run_id"]
        if any(x.get("run_id") == rid for x in ledger_rows(exp)) or any(x and x.get("run_id") == rid for x in exp_ledger.read_rejected(exp)[0]):   # a signal landed after `row` inserted the row or the layer wrote its rejected line: the session is on the books, a second line would count it twice and block the seal
            print("has-row")
            return 0
        plan = next((x for x in exp.plan_rows() if x["idx"] == int(kv["plan_idx"])), {})
        sj = os.path.join(run, "cycle", "claude.json")
        row = {"plan_idx": int(kv["plan_idx"]), "idx": int(kv["idx"]), "run_id": rid, "arm": plan.get("arm"), "status": "lost_session"}
        total = cycle_status.total_of(sj)
        if total is not None:
            row["cost"] = total
        for kind in ("note", "probe"):
            path = note_method.calls_log(exp, rid, kind)
            if not path.exists():
                continue
            c = note_method.logged_cost(path, sj, baseline=note_method.baseline_total(exp, rid, kind, sj))
            if kind == "note":
                row["note_launched"] = True
                if c is not None:
                    row["note_cost"] = c
            else:
                row["probe"] = plan.get("probe") or "unknown"
                if c is not None:
                    row["probe_cost"] = c
        exp_ledger.reject(exp, row, ExperimentError("session lost: %s" % kv["why"]))
    elif c == "lock":   # relay.sh holds this process for its whole life: `lock FILE RELAY_PID`
        import fcntl, signal
        f = open(r[0], "a+")
        owner, deadline = int(r[1]), time.time() + 5
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                f.seek(0)
                text = f.read().strip()
                pid = int(text) if text.isdigit() else None
                if (pid is not None and pid_alive(pid)) or time.time() > deadline:   # a dead holder's lock frees within a moment: wait for it
                    print("refused: another relay%s is running this experiment (%s is locked): one relay per experiment. Stop it, or wait for it to finish." % (" (pid %d)" % pid if pid else "", r[0]), flush=True)
                    return 0
                time.sleep(0.1)
        f.seek(0)
        f.truncate()
        f.write("%d\n" % owner)
        f.flush()
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)   # only SIGKILL (the relay's exit trap) or the relay's death ends the lock
        print("locked %d" % os.getpid(), flush=True)
        while pid_alive(owner):
            time.sleep(0.3)
    elif c == "leftover":
        exp = ledger_exp(r[0])
        d = r[1]
        try:
            sess = open(os.path.join(d, "cycle", "relay.session")).read().split("\n")
            rid = open(os.path.join(d, "run.id")).read().strip()
        except OSError:
            print("skip")   # not a session this relay made (or one cut short before its marker): it is not touched
            return 0
        if sess[0] != str(exp.dir):
            print("skip")   # another experiment's session
            return 0
        have = {x.get("run_id") for x in ledger_rows(exp)} | {x.get("run_id") for x in exp_ledger.read_rejected(exp)[0] if x}
        if rid in have:
            print("recorded")
        else:
            print("%s %s %s %s" % ("lost" if os.path.exists(os.path.join(d, "cycle", "relay.launched")) else "unlaunched", sess[1], sess[2], rid))
    elif c == "row":
        exp = ledger_exp(r[0])
        kv = dict((k, typed(k, v)) for k, v in (x.split("=", 1) for x in r[1:]))
        g = {}
        try:
            row_for(kv, g, exp)
        except Exception as e:   # the session is over and its cost known: a crash here must not lose it
            err = ExperimentError("building the row failed: %s: %s" % (type(e).__name__, e))
            exp_ledger.reject(exp, g or {k: v for k, v in kv.items() if k in ("plan_idx", "idx", "run_id")}, err)
            raise err from e
        print(exp_ledger.canon(exp_row.add_row(exp, g, exp_runstore.resolve_bin(exp))), end="")
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
