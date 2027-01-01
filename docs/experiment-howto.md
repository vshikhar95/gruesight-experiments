# How to run an experiment

This is the one walkthrough from an empty workspace to a sealed result. It was checked against `--help`, the scripts and the mock game. No real model was launched while writing it. Commands run from the repository root. `$PY` is the Python of section 1.

In six lines:

1. Set up once: a **workspace** (the folder that holds the database and every experiment's files) and a Python environment.
2. Write a **manifest** (`experiment.toml`: the plan) and make a **checkpoint** (a finished run that every planned run forks from).
3. A real experiment also needs a pre-registration, a checks file, a **rehearsal** and a **plumbing run** (`plumbing_run.sh`). Then `freeze` pins everything. An exploratory run skips all of that.
4. `scripts/stage_c/relay.sh --experiment experiment.toml` plays every planned run with an AI player and writes one ledger row per run.
5. At its end the relay runs `finish`: it verifies the ledger and **seals** it (locks it) if it is complete. `status.json` says where things stand.
6. Only a sealed, frozen, complete experiment can be analysed or exported.

## 1. One-time setup

**Workspace.** Pick an empty folder of its own and export it. The relay and the experiment tools have no fallback: if the variable is missing they stop.

```bash
export GRUESIGHT_WORKSPACE=~/gruesight-ws && mkdir -p "$GRUESIGHT_WORKSPACE"
target/release/gruesight workspace init     # creates gruesight.db there, and nothing else
```

The workspace is refused if it is `/`, your home folder or a folder that contains it, if it is under `~/Desktop`, `~/Documents`, `~/Library/Mobile Documents`, `~/Library/CloudStorage` or `~/Dropbox` (a sync tool may copy the database mid-write), or if it is on a network filesystem. Keep it apart from the game's `runs/` folder; the tests do. (For a playtest without the variable, the game's runs folder is its own workspace.)

**Python.** The gates run pytest, so the interpreter needs pytest, Python 3.11+ and SQLite 3.51.3 or newer (`/usr/bin/python3` is too old).

```bash
make venv                       # runs `uv sync`: creates .venv (Python 3.13, pytest from uv.lock); .venv/ is git-ignored. Override with `make UV="..." venv` if needed
export PY=$PWD/.venv/bin/python
```

`relay.sh` reads `PY`. If it is unset it uses `.venv/bin/python` when that exists, else it exits 2 and tells you to run `make venv` or set `PY`. For ad-hoc test runs use `uv run pytest`. It checks the SQLite version and pytest first and exits 2 with `relay: PY=... has no pytest` (or `...missing or has SQLite older than 3.51.3`) if either is wrong.

**Also needed.** The release binary (`cargo build --release`), `git` (the manifest must sit in a git repository, because `start` records its commit), and, for a real player, the `claude` command. The relay starts an OpenTelemetry collector from `tools/otelcol/otelcol` under the checkout it runs from (a separate download, git-ignored, so a fresh worktree has none; see `docs/reference.md`, "Agent traces"); `RELAY_NO_OTEL=1` skips it and reads cost from the player's result JSON, which is enough for Codex and the tool-loop; a Claude run without it has no record of its calls and is `INVALID_trace` (section 2).

## 2. The manifest

A TOML file. Unknown keys are an error. Every path in it is relative to the manifest's folder and must stay inside that folder or the game's runs folder. A demo on the mock game (`$DEMO` is any scratch folder; this is what `scripts/stage_c/test_relay.sh` builds):

```bash
DEMO=/tmp/pt-demo; mkdir -p $DEMO/game $DEMO/st/arms
printf 'adapter = ["python3", "%s/tests/mock_adapter.py", "--flights"]\nhash_interval = 30\n' "$PWD" > $DEMO/game/gruesight.toml
printf 'preset = "read"\n' > $DEMO/st/arms/r.toml; printf 'preset = "learn-free"\n' > $DEMO/st/arms/w.toml
git -C $DEMO/st init -q && git -C $DEMO/st commit -q --allow-empty -m base
```

```toml
name = "demo1"
game = "../game"                  # the folder with gruesight.toml
binary_pin = "<first 16 hex of: shasum -a 256 target/release/gruesight>"
cap_usd = 5
seed_order = 11
step_budget = 6
exploratory = true                # see section 11; a real experiment leaves this out
[guards]
session_ceiling_usd = 0.20
model = "haiku"
[[checkpoint]]
id = "ck"
run = "../game/runs/<checkpoint directory name>"
tick = 20
[[arm]]
id = "none"
config = "arms/r.toml"
readers = 2
[[arm]]
id = "ref"
config = "arms/r.toml"
readers = 3
chains = 1
writers_per_chain = 2
writer_config = "arms/w.toml"
```

`$PY scripts/stage_c/experiment.py plan experiment.toml` prints the plan (here 7 runs: the writers first, then the readers, shuffled by `seed_order`) and writes nothing. Run it to check the manifest.

**Top level.**

| Key | Meaning (default) |
|---|---|
| `name` | Plain identifier. The experiment's id is `<game folder name>/<name>`. Required. |
| `game` | The game folder. Required. |
| `binary_pin` | The start of the sha256 of the binary this experiment runs. The relay copies the binary into the experiment folder and refuses (exit 5) if it differs. Required. |
| `cap_usd`, `stop_at` | `cap_usd` (required) is the spend cap. `stop_at` is the share of it at which the relay stops (0.8). |
| `seed_order` | Seed of the run order. Required. |
| `step_budget` | Steps a run may take (none). The relay refuses a plan row with no step budget. An arm may set its own. |
| `order` | `shuffled` (default) or `balanced` (each arm gets its share of reader slots). |
| `exclude` | Optional exclusion rules for `verify` and the analysis: `leak`, `zero_act`, `ended_early` (default `leak` and `zero_act`; `invalid` is always excluded). |
| `exploratory`, `plumbing` | Booleans (false). Sections 11 and 6. Not both. |
| `prereg` | The pre-registration file (section 4). Needed to freeze. |
| run settings | Every run setting below may also be set here, for all arms; an arm's own value wins. |

**`[guards]`.** `session_ceiling_usd` (one run's cost limit) and `model` (the Claude player's model, passed to `claude --model`, unless a `[player]` table says otherwise; also the default of the writer) are required. `writer_model` and `writer_ceiling_usd` limit a note method's fresh `ask` call (default: `model`, and the reflect ceiling; on an arm that Claude does not play, the call goes to the arm's own player model and `writer_model` is not used). `reflect_ceiling_usd` limits a note method's resumed call; it is a number, and only needed when an arm has a note method (a string such as `"3x pilot median"` is refused unless `RELAY_PILOT=1`, which uses 0.10). **The ceilings must equal the note method's own.** A method's `model` is optional: without one (as in `reflection`) its calls use the arm's own player model. The reflect ceiling must equal the `ceiling_usd` of the note method's resumed call, and the writer ceiling the `ask_ceiling_usd` of its fresh call (the method's file in `note-methods/`; `reflection` declares 0.10). A guard that differs, lower or higher, is refused with `arm X: note M declares ceiling_usd 0.1 for its player calls, the guards say 0.05`. `plan` reports that for a manifest that is not exploratory; the models are compared at the freeze.

**`[[checkpoint]]`** (at least one). `id`, `run` (a closed run in the game's runs folder) and `tick` (where to fork it). See section 3.

**`[[arm]]`** (at least one). `id`, `config` (a run-settings file; `preset` is one of `play`, `read`, `learn`, `learn-free`, `told`, `assisted`) and `readers` are required. Optional: `chains` and `writers_per_chain` and `writer_config` (writers play first, one chain at a time, in turn on one shared notebook; reader *j* reads a copy of chain *j mod chains + 1*), `checkpoint` (default: the first), `notebooks_from` (a transfer arm: its readers read another arm's chain notebooks and it has no chains), `note_method` and `probe` (ids of `note-methods/<id>.toml` and `probes/<id>.toml`), and the run settings below.

**A note method belongs to an arm's writers.** The relay runs it after each writer run and never after a reader. So the rule is per role: a writer's run settings write notes after the run if and only if the arm names a `note_method` (otherwise the relay refuses before spending), and a reader never runs a note method: a reader whose settings write notes after the run (`reflect-self`, `reflect-writer`) is refused with `readers never write notes`, while a reader on a preset that writes during play (`learn-free`) is accepted. One arm may hold both: writers that reflect and plain readers that only read. `plan` refuses a `note_method` on an arm with no `chains`. Which presets write notes: `learn` reflects by itself after the run (`memory.write = "reflect-self"`) and needs a `note_method`; `learn-free` lets the player write during play and needs none; `play` with `[memory] write = "reflect-writer"` also needs one; `read`, `told` and `assisted` write nothing. The old study's `learn` arm is a `note_method` with `learn` writers, and its `lmgame` arm a `note_method` with `play` writers and `[memory] write = "reflect-writer"`, each with `read` readers in the same arm.

An arm config may carry a disguise. Its `[lexicon]` path is relative to the arm config and must stay inside the game's runs folder, for example `[lexicon]` with `file = "../../game/runs/lexicon-sdlpop.toml"` for an arm config in `st/arms/`. A checkpoint is not itself disguised: the disguise applies to the runs forked from it. The relay hands the binary a copy of the arm config, so it rewrites the config's relative `[lexicon] file` and `[memory] notebook` to absolute paths (resolved from the arm config's own folder) in that copy; the binary then confines them as always. `plan`, `gate` and `freeze` do not resolve these paths: a path that is wrong or leaves the runs folder is first seen when the relay forks the first run, which stops before any player is launched (nothing is spent).

**Run settings** (per arm or at the top level; the relay writes them into each run's `[store]` table). The manifest is checked when it loads, with the binary's own rules, so a value the binary would refuse is refused by `plan`, `freeze`, `gate` and the relay alike:

| Key | Meaning (default) |
|---|---|
| `step_budget` | The arm's budget (else the manifest's). The harness closes the run on the step that spends it. |
| `goal`, `goal_text` | The game event that reaches the goal, `kind` or `kind[key=value]`, and the goal in the words every player reads (the event itself). The run closes `goal_reached` on that very tick. |
| `lose` | The game event that loses the run, written like `goal`. The run closes `lost` on that very tick (none: a run plays on after a death). |
| `tick_budget` | Ticks a run may play, from its checkpoint; the run closes `tick_budget` after the last one, in the middle of a step if need be (none). `budget_shown` covers it too. |
| `budget_shown` | `hidden`, `start` or `every_step`: whether the player is told the budget (`hidden`). |
| `claims_told` | Whether the player sees each note's status tag (false). Only notes made before 2026-12-30 can carry a claim to check, so for new notebooks leave it out. |
| `note_limit` | Longest note in characters (500; from 1 to 4000). |
| `turn_cap` | Hidden limit on model turns (3 x the step budget). At least 1, and not below the step budget (a smaller cap would end every run at the cap). The relay gives it to the player's CLI as `--max-turns`; when the CLI stops there the relay closes the run `turn_cap`. |
| `step_deadline_secs` | Wall seconds one step may keep the game busy before the daemon kills it and closes the run `adapter_failed` (300). Raise it for a slow game. At least 1. |
| `continue_until_budget` | Whether a player that stops before its run is over is told to go on (true, for every connector: see "A goal, a loss and limits" in [the gruesight reference](https://github.com/vshikhar95/gruesight/blob/main/docs/reference.md#a-goal-a-loss-and-limits)). `false` lets it stop. Not on the run row: the ledger and MLflow take it from the manifest. |
| `max_resumes` | This many such reminders in a row with no step between them (5), and the run closes `player_stuck`. At least 1. Same source as above. |
| `told_placement` | `help`, `system` or `every_turn`: where `gruesight play` puts the told text (help). Refused for `langchain`. Same source as above. |
| `why` | `true` adds an optional `why` string to the `step` tool; it is logged, never fed back (false). Refused for `langchain`. Same source as above. |
| `history_steps` | Each request of the tool-loop or langchain connector carries only the last N rounds (all of them). At least 1. Same source as above. |
| `rebuild_secs` | Wall seconds the daemon may take to rebuild the game by replay when it starts (600). The relay no longer overrides it. At least 1. |

`transport` and the step grain are the same for the whole experiment, over every row that has a run (an excluded or replaced row too). The player-visible surface (`surface_sha256`) and the prompt the player was sent (`prompt_sha256`, the hash of `cycle/prompt.txt`, which the relay computes) are one per arm and role over the kept rows. `verify` blocks a mixture. So does an arm whose rows mix `connector`, `provider` or `player_model`, and an experiment with more than one `launcher_sha256` (one value covers `players/claude-mcp` and every other connector folder the arms use). The row's `model` is what the player's result says ran; `verify` blocks an `ok` row whose model does not match the row's `player_model` by the model rule above.

**Who plays: `[player]` and `[arm.player]`.** With no table, every arm is played by Claude through `players/claude-mcp` with `guards.model`. A top-level `[player]` table changes that for all arms, and an arm's `[arm.player]` table overrides it key by key (the arm wins). Both go **before `[guards]`** (a table ends the top-level keys), and `[arm.player]` goes right after its `[[arm]]` keys. One resolver (`experiment.player_of`) reads them, so the relay, the gates, the plumbing twin and `verify` all see the same player. Keys:

| Key | Meaning |
|---|---|
| `connector` | `claude-cli` (default), `codex-cli`, `langchain` or `rig` (wraps `gruesight play`, built on `rig-core`). `langchain` needs `make langchain` once (`players/langchain/README.md`). |
| `model` | Required unless the connector is `claude-cli`, which defaults to `guards.model`. |
| `provider` | `langchain` and `rig` only, required: `openrouter`, `nvidia`, `openai-chat`, or `local`. `anthropic`, `openai-responses` and `gemini` are refused: no cost is reported for them, so no dollar ceiling could hold. |
| `base_url` | `langchain` and `rig` only, an http(s) URL. `local` requires a loopback host (`localhost`, `127.0.0.1`, `::1`; default `http://localhost:11434/v1`); `nvidia` allows only `integrate.api.nvidia.com`; `openai-chat` with `base_url` requires `api_key_env`; pointing non-`openrouter` providers at `openrouter.ai` is refused. |
| `api_key_env` | `langchain` and `rig` only (refused for `local`), optional uppercase env var name (e.g. `DEEPSEEK_API_KEY`, `LITELLM_API_KEY`) overriding the provider's default key variable. |
| `max_tokens` | `langchain` and `rig` only, optional positive integer token cap per invocation (`input + output`, fail-closed on `tokens_unknown`). For `openai-chat` endpoints that do not return JSON body `usage.cost` (e.g. OpenAI, DeepSeek, Groq, stock LiteLLM), setting `max_tokens` lets a reply omit its cost, so that the token cap holds the spend. A cost that is reported still counts: `cost` is the sum of it and `guards.session_ceiling_usd` stops the session on it. The row's `cost_basis` is `reported` when every request reported a cost, else `unreported`: then `cost` is only what was reported (0 when nothing was), and the rest counts as nothing toward the experiment's `cap_usd`. Needs a `gruesight` with `play --allow-unknown-cost`. |
| `allow_paid` | `langchain` or `rig` with `openrouter` only (false). The rule is `gruesight play`'s: a `:free` model needs nothing; any non-`:free` OpenRouter model needs `allow_paid = true` and `guards.session_ceiling_usd > 0` (and stops immediately with `cost_unknown` if a response omits cost). The cost cap `guards.session_ceiling_usd` is always passed to the player (omitted for `rig` on `nvidia`, which is a trial endpoint); a session over it aborts the relay with exit 4, as for Claude. |
| `wall_secs` | Required for `codex-cli`, refused otherwise. Codex has no turn or cost cap, so the relay's wrapper stops it after this many seconds and the run closes `turn_cap`. |

Loading refuses: a key the connector cannot take, an unknown connector or provider, a model or provider missing, a bad `base_url`, a paid OpenRouter model that `play` would refuse, a `note_method` or `probe` whose calls the arm's player cannot make (`resume` continues the player's session, `ask` is a fresh question; every connector can do both), and arms that mix transports (`claude-cli`, `codex-cli` and `langchain` use `mcp`, `rig` uses `tool_loop`: so an open model through `langchain` can be in one experiment with Claude or Codex, and one through `rig` cannot). Because the tables merge key by key, a manifest that mixes connectors puts the player keys in the arms' tables and none at the top, or an arm inherits keys it cannot take (for example `wall_secs`).

The player tables are in no plan row, but the manifest is pinned and every plan row carries its sha, so editing `[player]` after the freeze is refused by the gate (`pin ... changed`, `the plan differs from the freeze`). One example per connector:

```toml
# Claude, the default (no table), or a Claude arm of another model:
[player]
connector = "claude-cli"
model = "haiku"            # defaults to guards.model

# Codex through your ChatGPT login (`codex login`; ~/.codex/auth.json must exist):
[player]
connector = "codex-cli"
model = "gpt-5"
wall_secs = 1800           # the wall time that ends a session

# an open model through LangChain, on NVIDIA's free trial service (or provider = "openrouter", "openai-chat", or "local"):
[player]
connector = "langchain"
provider = "nvidia"
model = "nvidia/nemotron-3.5-lightning-30b-a3b"

# an open model through OpenRouter, free tier, on the built-in Rig loop (`gruesight play`):
[player]
connector = "rig"
provider = "openrouter"
model = "qwen/qwen3-coder:free"

# a local model through Ollama (no key, no cost):
[player]
connector = "rig"
provider = "local"
model = "llama3.2"
base_url = "http://localhost:11434/v1"   # optional: this is the default
```

A Claude arm and a Codex arm in one experiment: no top-level `[player]`, and `[arm.player]` with `connector = "codex-cli"`, `model` and `wall_secs` under the Codex arm only.

**The provider key.** The relay reads the arm's key variable (`OPENROUTER_API_KEY`, `NVIDIA_API_KEY`, `OPENAI_API_KEY`, or custom `api_key_env`) from its own environment and hands it to the player on an inherited file descriptor (never in a command line), and only for a row of that provider; it is never written to a file or the log. Put it in the environment before you start the relay, for example `set -a; . ./.env; set +a` (with `.env` holding `OPENROUTER_API_KEY=...`, git-ignored), then run `relay.sh`. The gate checks that the variable is set and not empty. OpenRouter's "bring your own key" is not supported: `usage.cost` would be only OpenRouter's fee, not the model's price.

What the ledger records for each row, stamped by the harness from the resolver and never from the child: `connector` (the launcher), `provider` (who served the model: `anthropic`, `openai`, `openrouter`, `nvidia`, `local`), `player_model` (the model asked for), `cost_basis`, `preset` (from the arm config), `tokens_in` and `tokens_out` (from the child's result), `run_config_sha256` (the exact config file the binary was handed) and the run's effective `budget_shown`, `claims_told`, `note_limit`, `turn_cap`, `step_deadline_secs` and `rebuild_secs`. The first four of those last six are read from the run itself (a fork's `[store]` is laid over its parent's, so the manifest's value may not be the effective one) when the binary prints them, else left out; the deadlines are the plan's value, else 300 and 600. `cost_basis` is `reported` (Claude, and OpenRouter's own `usage.cost`; a free model reports 0), `local` (a local server, so 0), `trial` (NVIDIA's hosted trial service: limited in rate, not charged, so 0) or `subscription` (Codex under a ChatGPT login: the cost of 0 is **not** money spent, only tokens are recorded).

**The player's own record.** After each run the relay stores what the player's model said and called (its model turns) in the database, and the row pins them with `turns_sha256`. It also checks the record for calls outside the game tools: a run whose record is missing, or shows such a call, gets the status `INVALID_trace` and is excluded like any other invalid run. The findings are in the run's `cycle/trace-check.json`. For Claude the record is the collector's log, so with `RELAY_NO_OTEL=1` every Claude row is `INVALID_trace`.

**One model rule.** For `claude-cli` a row's model must contain the wanted one (`haiku` in `claude-haiku-5-5`), as always. For the other connectors the ids are compared after lowercasing and dropping a trailing `:free` and `:latest`: `qwen/qwen3-coder:free` matches an echoed `qwen/qwen3-coder`, `llama3.2` matches `llama3.2:latest` and does **not** match `llama3.2-vision`. The wanted model is the row's `player_model` (every row has it once the manifest has any player table; older rows and manifests use `guards.model`). A result with no `modelUsage` is `unknown_model` and aborts the relay (exit 3): the child must report the model that actually ran, never the one requested.

**`[rehearsal]`.** The dress rehearsal's model of the world: `base_rate` and `base_rate_sha256` (a pilot's output, `{"runs": [{steps, ticks, deaths, episodes, end_reason}, ...]}`, cited by hash), `seed`, `deaths_per_step`, `chain_sd`, `zero_step_rate`, `invalid_rate`, `note_fail_rate`, `effect` (death-rate ratio per arm); optional `overdispersion`, `leak_rate`, `step_spread`, `reports` (`holm`, `ci`). Required to freeze, never for an exploratory run. See `scripts/stage_c/exp_rehearsal.py`.

## 3. Checkpoints

A checkpoint is a finished run with the game already past its intro. Every planned run forks it at `tick`. Make one with the commands you use to play, then close it:

```bash
RB=target/release/gruesight
CK=$($RB new $DEMO/game --start level1 --seed 0 2>/dev/null | sed -n '1s/^run //p')   # prints the run directory
$RB act $CK --game $DEMO/game hold right 20 && $RB act $CK --game $DEMO/game hold right 20
$RB close $CK --reason closed_by_harness --game $DEMO/game
$RB run-counts $CK       # JSON: steps, ticks, deaths, run_sha256 (the freeze pins that sha)
```

Put its folder name in the manifest's `run`. The run lives under the game's `runs/` folder and has a `run.id` file. To find the checkpoints a game already has, list `<game>/runs/` (a run directory holds `run.id` and `trace.jsonl`), or read the `checkpoints.txt` of an earlier study's report folder.

**A checkpoint fixes its run's mode, facts and strictness; a fork cannot change them.** An arm whose preset needs other facts or another mode (`told` needs the `told` fact, `assisted` the `assisted` mode) therefore needs its own `[[checkpoint]]`, made that way, and the arm names it with `checkpoint = "<id>"`. Otherwise the first fork of that arm fails (`run fixes mode=blind; fork cannot change it`), in the relay after earlier runs were paid for; the plumbing run catches it, `plan` does not.

```bash
$RB new $GAME --start level1 --seed 0 --facts experience,told      # for a `told` arm
$RB new $GAME --start level1 --seed 0 --mode assisted              # for an `assisted` arm
# then, for each: a few steps (`$RB act <run> --game $GAME wait 4`) and `$RB close <run> --reason closed_by_harness --game $GAME`
```

**An old run.** A run recorded before the run store has no `run.id`. The freeze refuses it and names `gruesight import`. Import it:

```bash
$RB import <old run dir> --game <game dir>      # writes <old run dir>-imported; the old directory is not changed
```

The game folder must be a git repository that contains the commit the old run is pinned to (otherwise: `run is pinned to commit ... is not in a git repo`). `import` and `new` write under the game's runs folder. To leave a real game's folder untouched, work on a clone: `git clone <game> $SCRATCH/game`, copy its `gruesight.toml` if that file is not committed, copy the old run (and any lexicon file) into `$SCRATCH/game/runs/`, and give the commands `--game $SCRATCH/game`.

The import replays the run to verify it, stores it as one step per input, and closes it. A second import is refused (one old run is one stored run). If it was interrupted, run the same command again. Details: `docs/reference.md`, "Legacy runs".

## 4. The pre-registration and the checks file

For a frozen experiment, two files sit beside the manifest. Set `prereg = "prereg.md"`.

`prereg.md` has a section headed `D, ...` (data strategy) and one headed `A, ...` (answer strategy). Every bullet and table row in them carries a claim tag, `{C:<id>}`, or `{C:manual: <who>, <when>: <reason>}` for something code cannot check. Any other line in those sections is refused.

`prereg_checks.py` holds one pytest test per claim: `@pytest.mark.claim("<id>")` plus `@pytest.mark.pre` (runs at freeze and at every start) and/or `@pytest.mark.post` (runs in `verify`, on the ledger rows as `ctx.rows`). Every tag needs a test and every test a tag. A skipped test counts as a failure. It also supplies the rehearsal's hooks: `rehearsal_decide(rows, manifest, rng)` and a non-empty dict `rehearsal_broken` of known-wrong variants the rehearsal must catch. Copy `scripts/stage_c/prereg_checks_template.py` (its docstring is the contract) and see the small example in `scripts/stage_c/conftest.py` (`PREREG`, `CHECKS`, `REHEARSAL`).

**What the rehearsal asks of `rehearsal_decide`.** The rehearsal simulates the whole ledger 1000 times under each of two nulls (`sharp_null`, `weak_null`) and 400 times under the planned effect, and calls your hook on each. It refuses to pass unless: the hook's `reject` rate under each null is between 0.03 and 0.07 (`FPR_BAND`); the `clear_null` rate under the planned effect is at most 0.07 (when you return it); the `family_reject` rate under each null is at most 0.065 (when the manifest's `reports` lists `holm`); and every structural canary and every `rehearsal_broken` variant is caught (it moves the null reject rate or the power by more than three standard errors). Thresholds are in `exp_rehearsal.py` (`FPR_BAND`, `CLEAR_NULL_MAX`, `HOLM_MAX`). So the rule must be a calibrated test, not a raw difference: a toy "difference above 0.03" rule rejected 77% of the time under the null and failed. Advice: use a real test statistic with a cutoff you tune until the null rate sits near 0.05; the rehearsal writes `rehearsal.json` even when it fails, so read the printed rule table and adjust.

## 5. Rehearse

Put the experiment folder (manifest, pre-registration text, checks file, arm configs, base-rate file) **inside the repository that holds `scripts/stage_c`**, for example `reports/<study>/` (the game path and a lexicon path in an arm config are then relative from there). The freeze pins files by repository-relative path, and a separate stand-alone git folder makes `freeze` refuse with `... is outside the repository`. `rehearse` needs the folder committed: it refuses with `no git commit for <dir>` until HEAD exists. (The plumbing run, section 6, needs no commit.)

```bash
GRUESIGHT_BIN=$PWD/target/release/gruesight $PY scripts/stage_c/experiment.py rehearse path/to/experiment.toml [--keep]
```

It simulates the whole ledger many times in a scratch workspace (the real workspace is never opened), runs your decision hook on the simulated rows, and checks that the planned broken variants are caught. It writes `rehearsal.json` beside the manifest and prints a table of what the plan can and cannot detect. Exit 0 only if it passed. `--keep` leaves the scratch workspace and prints where. The freeze needs a passing, current `rehearsal.json`.

## 6. The plumbing run

(`plumbing_run.sh` refuses an exploratory manifest, so an exploratory pilot is checked by `plan` and `gate` only; to run the plumbing on it anyway, copy the folder, drop `exploratory` and change `name`.) A real frozen experiment must first have been shown to work end to end. That is a **plumbing run**: a twin manifest with `plumbing = true`, the same plan shape, pointed at the mock game and played once through the whole relay with a stub player. One command does all of it:

```bash
scripts/stage_c/plumbing_run.sh [--keep] path/to/experiment.toml
```

It needs the release binary (`RELAY_SRC_BIN`, default `target/release/gruesight`; run `cargo build --release` first, or set `RELAY_SRC_BIN`, when the checkout you run from has none) to be the one the manifest's `binary_pin` names, and the Python of section 1. It derives the twin by code (`exp_plumbing.twin_manifest`), builds a scratch workspace, a mock game with one finished run per checkpoint and a scratch copy of the repository (the freeze needs its files committed), freezes the twin there, runs the real `relay.sh --experiment` on it (gate, start, MCP play, note methods, rows, finish, verify, seal), and writes `plumbing.json` beside your manifest with `experiment.py plumbing`. Nothing else is written beside your manifest. The scratch directory is under the system temp directory, and the run daemons' sockets are in `<workspace>/sockets` of that scratch workspace, or in `/tmp/gruesight-sockets-<uid>` when the workspace path is too long for a socket name; no environment variable (`TMPDIR`, `XDG_RUNTIME_DIR`) moves them. No real model is called and nothing is spent. `--keep` leaves the scratch directory and prints where.

What the twin keeps from your manifest: the arm ids and order, `readers`, `chains`, `writers_per_chain`, `checkpoint` ids, `notebooks_from`, `note_method`, `probe`, `step_budget` and every run setting (top level and per arm), `seed_order`, `order`, `exclude`, `binary_pin`, and `guards.model`, `writer_model`, `writer_ceiling_usd` and a numeric `reflect_ceiling_usd`. What it replaces: the name (`<name>-plumbing`), the game and every checkpoint (a mock-game run made with the real checkpoint's mode, facts and strictness, since a fork cannot change them, forked at tick 20), the prereg and checks (one claim), the session ceiling (0.20), the cap, and each arm config (cut to `preset`, `mode`, `strict`, `window`, `memory` and `who`). It leaves out `exploratory`, `rehearsal` and `stop_at`. The record is refused unless the twin's plan shape (the arms, counts, step budgets, note methods, probes and run settings) equals yours.

What it does not exercise: the real game, the real model and its prompts, a disguise's leak check (the twin has no lexicon), what any model would say (the stub answers a play, a resume and a note method's fresh `ask` call with canned results), and your step budget's real length of play on a real game. A large `step_budget` makes the run long, because the stub plays all of it.

On success it prints what it ran and where, ending `plumbing: wrote .../plumbing.json`, and exits 0. On a failure it prints `plumbing: FAILED: <step> failed (exit N):` and the last 25 lines of that step (run again with `--keep` for the relay's whole output, `<scratch>/relay.out`) and exits 1; a manifest it cannot use (no binary, a binary that is not the pin, an exploratory or plumbing manifest) exits 1 or 2 with the reason before anything is built. The record accepts only a sealed, complete, frozen, plumbing-marked twin of the same plan shape that ran under the current `scripts/stage_c` files, so edit no code between the plumbing run and the freeze. Its rows are marked `plumbing`, and `analyse` and `export` refuse it.

## 7. Freeze

```bash
GRUESIGHT_BIN=$PWD/target/release/gruesight $PY scripts/stage_c/experiment.py freeze path/to/experiment.toml
```

Commit every file first (the manifest, prereg, checks, arm configs, `rehearsal.json`, `plumbing.json`, the base-rate file). The freeze writes `freeze.json` beside the manifest: the claims, the plan's hash and a **pin set**, the hashes of everything the result depends on (all of `scripts/stage_c`, `note-methods`, `probes`, `players/claude-mcp` and `schema`, the binary, its schema hash, each checkpoint's `run_sha256`). Commit `freeze.json` too, and do it before `gate` or the relay: both refuse with `the freeze record changed: <path>/freeze.json is not committed` until it is. In order: `experiment.py freeze experiment.toml`, then `git add <folder>/freeze.json` and `git commit`, then `experiment.py gate experiment.toml` (it prints nothing and exits 0 when it passes).

A refusal exits 2 and prints `experiment: <reason>`, one reason per line: `claim X has no check`, a test that did not pass, a pin that is not committed, a missing or stale `rehearsal.json`, `the manifest has no [rehearsal] table`, a legacy checkpoint. Fix and run again. `freeze.json` is written once: a changed freeze after the experiment has started needs a new experiment `name`. `$PY scripts/stage_c/experiment.py gate experiment.toml` runs the start gate by itself (exit 6, `gate: <reason>` per line); the relay runs it at every start.

## 8. Run the relay

```bash
GRUESIGHT_WORKSPACE=~/gruesight-ws scripts/stage_c/relay.sh --experiment path/to/experiment.toml
```

It needs `GRUESIGHT_WORKSPACE` (exit 2 without it), the manifest, and the pass of the start gate before anything is spent. It spends real money with a real player: `session_ceiling_usd` limits one run, `cap_usd * stop_at` the experiment. For every planned run it:

1. forks the checkpoint at its tick with the arm's settings, and writes a marker file;
2. starts the run's daemon (the process that owns the game engine and commits steps);
3. launches one isolated player through the arm's launcher (`players/claude-mcp/run-child.sh` for Claude, `players/codex/relay-child.sh`, `players/langchain/run-child.sh`, `players/rig/run-child.sh`; section 2, "Who plays") with the arm's model (`guards.model` unless a player table says otherwise) and `--max-turns` the turn cap. Every launcher is called `<launcher> <max-turns> <prompt> --output-format json` with `GRUESIGHT_MODEL`, `GRUESIGHT_PROVIDER`, `GRUESIGHT_BASE_URL`, `GRUESIGHT_API_KEY_ENV`, `GRUESIGHT_MAX_COST_USD`, `GRUESIGHT_MAX_TOKENS`, `GRUESIGHT_ALLOW_PAID` and `GRUESIGHT_WALL_SECS` in its environment and prints one Claude-shaped result JSON;
4. closes the run if the player stopped early (`turn_cap` if its result says it hit the turn limit, else `closed_by_harness`);
5. exports the run, replays it, runs the arm's note method and probe, and a leak check for a disguised run;
6. writes one ledger row, then checks that the model that ran is the manifest's and the cost is under the ceiling.

It resumes: a planned run that has a row is skipped, so after a crash run the same command again. A leftover session from a killed relay is closed and recorded first (its cost goes to `rejected.jsonl`, which blocks the seal until you resolve each line). An edited manifest is refused. A writer whose note method failed is replaced once; a chain that ends with fewer than two notes gets one replacement chain. One relay per experiment: the relay takes an exclusive lock, `<exp>/relay.lock`, for its whole life (`flock`, held by a small helper process that ends with the relay, so a killed relay leaves no stale lock). A second relay on the same experiment is refused with `another relay (pid N) is running this experiment` (exit 2) before it recovers or runs anything. Everything the relay prints on stderr is also appended to `<exp>/relay.log`.

| Exit | Meaning |
|---|---|
| 0 | Done, or stopped at the cost cap. |
| 2 | Setup error (no workspace, bad interpreter, bad manifest, edited manifest, a leftover run to resolve). |
| 3 | A model other than the manifest's ran, or the model could not be read. |
| 4 | A run over its ceiling, or of unknown cost (a note method's included). |
| 5 | The pinned binary changed. |
| 6 | The start gate refused (freeze record, pins, claims, `pre` tests, launcher, or a sealed experiment). |
| 7 | The ledger check failed: after exit 0 the experiment is not sealed. |

The last lines of the relay's output name the problem. `finish` runs at every exit after the experiment starts: after exit 0 it seals if complete; after exits 2 to 6 it runs `finish --no-seal` (verify and `status.json`, never a seal). Per-run files are in section "Where things live".

## 9. Finish, verify, seal, unseal

The relay calls these; you can too. `$PY scripts/stage_c/experiment.py <command> experiment.toml`, with `GRUESIGHT_BIN` set (else the experiment's pinned binary is used).

- `verify`: prints the verdict as JSON; exit 0 only if `complete`. It re-reads each run's counts from the store and compares. A finding is **blocking** (the verdict is `incomplete`, no seal) or a **flag** (reported only). A planned row with no run, a row that disagrees with the store, a mixed surface, prompt, transport or step grain and a `rejected.jsonl` line all block. So does a kept run that ended early (turn cap, closed by the harness, quit): the seal needs every kept run to end by spending its budget. A pre-registration that wants to keep such runs out lists `ended_early` in the manifest's `exclude`; they are then excluded and reported as flags (design section 11 says `verify` "flags" them: blocking by default, with this opt-in exclusion, is the fail-closed reading).
- `finish [--no-seal]`: verify, seal if the verdict is `complete` or `stopped_at_cap`, write `status.json`. Exit 0 sealed, 7 not sealed, 2 nothing to read. Sealing twice changes nothing.
- `status.json` (in the experiment folder, advisory, never read by a gate) has `state` (`complete`, `stopped_at_cap`, `incomplete` or `verify_failed`), the `verify` findings, row, spend and `rejected` counts, and the seal history.
- `unseal experiment.toml --reason "text"`: reopens a sealed experiment and records why. Rows are append-only: a botched experiment is a new `name`, not a reset.

## 10. Analyse and export

A pilot's base-rate file is generated, not typed: `$PY scripts/stage_c/experiment.py base-rate pilot/experiment.toml` writes `base-rate.json` beside the pilot's manifest from its sealed rows (per run `steps`, `ticks`, `deaths`, `episodes` as a count, `end_reason`, `turn_cap`, `run_id`, `run_sha256`, plus the seal's `records_sha256`) and prints the path and the file's sha256, which the next manifest's `[rehearsal] base_rate_sha256` cites. It refuses an unsealed experiment. Works on an exploratory experiment.

```bash
$PY scripts/stage_c/experiment_analyze.py experiment.toml [--json]   # the report: per arm and role, from the sealed ledger rows only
$PY scripts/stage_c/experiment.py export experiment.toml             # writes records.jsonl in the experiment folder; prints its path and sha
```

Both refuse an experiment that is not sealed with a `complete` verdict (`stopped_at_cap` too), an exploratory one (analyse) and a plumbing one. `analyse` needs the pinned binary, because `verify` runs again. `export` refuses a folder inside a git work tree.

### Compare runs in MLflow (optional)

MLflow is a search index over sealed experiments: one MLflow experiment per experiment ID, one MLflow run per ledger row. It is local only, one SQLite file you can delete and rebuild, and nothing reads it back into analysis. Export the records first (above), then:

```bash
GRUESIGHT_WORKSPACE=$WS uv run --group mlflow python scripts/mlflow_export.py $WS/experiments/<game>/<name>/records.jsonl --store sqlite:///$WS/mlflow.db
```

```bash
make mlflow-ui GRUESIGHT_WORKSPACE=$WS
```

`$WS` is the workspace's absolute path. Then open http://127.0.0.1:5001 (`MLFLOW_PORT=...` for another port; macOS uses 5000 itself). If `uv` is wrapped, add `UV="pmg uv"`.

**Use these two commands, not a bare `mlflow`.** MLflow (3.18.0, checked 2026-12-01) sends anonymous usage data by default (installation and session IDs, versions, event names; no run contents seen) and fetches a model price list from GitHub. The exporter and `make mlflow-ui` switch both off. The telemetry switch does not cover a few UI pages that load assets from other sites (the GenAI prompt editor, map views); gruesight data has no use for them. The UI also has an **MLflow Assistant** panel that opens by itself and offers to answer questions with an AI model: close it, because anything asked there goes to that model.

- **Filter** in the runs table, for example `params.arm = "none" and params.model = "claude-haiku-5-5"` or `tags.end_reason = "step_budget"`. To compare across experiments, select several experiments in the left list; every run carries `experiment`, `records_sha256` and its git commit as tags and `game` as a param.
- **Params:** `game`, `arm`, `role`, `idx`, `chain`, `seq`, `checkpoint`, `model`, `note_model`, `note_method`, `probe`, `step_budget`, `transport`, `config_sha256`, and who played and how: `connector` (`claude-cli` for a row that has none), `provider`, `player_model`, `cost_basis`, `preset`, `budget_shown`, `claims_told`, `note_limit`, `turn_cap`, `step_deadline_secs`, `rebuild_secs`. **Metrics:** `steps`, `ticks`, `deaths`, `episodes`, `first_death_step`, `cost`, `note_cost`, `probe_cost`, `tokens_in`, `tokens_out`, `notes_written`, `leak_hits`, `nb_read_entries`, and per episode `episode_steps`, `episode_ticks`, `episode_death`. `run_config_sha256` is a tag.
- **Not filterable:** `data_policy` (a table in rows written until 2026-12-29), and everything of a row written before the ledger held it (no `provider`, `preset` or settings: the pilot `sdlpop/base-rate-pilot-2026-12-01b` has none of them). `transport` is how tools reach the player (`mcp`, `tool_loop`), not who serves the model: that is `provider`. A `cost_basis` of `subscription` means a `cost` of 0 is not money spent. `config_sha256` tells two arm configs apart, `run_config_sha256` two effective run settings.
- **Every row of the ledger is there**, including runs the analysis excludes. Before reading an average, filter on `tags.status = "ok"` and, if the manifest excludes early endings, `tags.end_reason = "step_budget"`. MLflow's averages are not the analysis.
- **Refused:** an unsealed experiment, a `records.jsonl` that is not the current seal (export it again), a store that is not a local `sqlite:///` file, and a store inside a git work tree. Exporting the same records again changes nothing. After an unseal and re-seal, delete the store file and export every experiment you want again.

## 11. An exploratory run

Set `exploratory = true`. Use it to try a plan, a player or a game before you commit to a frozen one. It needs no prereg, checks, rehearsal, plumbing record or freeze; the start gate still checks the launcher and that the experiment is not sealed. Its rows carry `exploratory: true`, it can be run and sealed, and `analyse` refuses it for good: its numbers never become a result. A frozen experiment cannot be restarted as exploratory, nor the reverse.

## What is not here yet

- **The paid pilot was run on 2026-12-01** (six no-notes Haiku runs, step budget 40, budget hidden). A study that shows the budget or uses another model or checkpoint needs its own pilot.
- **Rebuilding the binary after a commit changes its `binary_pin`** (the build stamps the git commit). Build once after the last commit, write that pin, and do not rebuild before the relay starts. The relay checks the pin before it records the experiment's start, so a refused pin (exit 5) records nothing and uses up no `name`; fix the pin (or rebuild) and run the same manifest again.
- **Proven live once per connector (2026-12-01)**, on the mock game and on SDLPoP: tool loop with OpenRouter `nvidia/nemotron-3-ultra-550b-a55b:free` and with Ollama `qwen3-coder:30b`, Codex `gpt-6-luna`, Claude `haiku` (with a resumed reflection). `llama3.2` made no valid tool call. The largest-context free OpenRouter model hit an upstream 429. Pick models you have seen play.
- **`tokens_in` is not comparable across connectors:** Claude's count leaves out cached input, while Codex's, the tool loop's and LangChain's include it.
- **The OpenRouter key never appears in an argv.** The relay gives the player its name (`GRUESIGHT_KEY_ENV`) and hands the value on an inherited file descriptor (fd 7, written by a shell builtin), so `ps` does not show it. It is never written to a file or log; processes of the same user can still read the player's environment while it runs.
- **`turn_cap` means different things per connector:** Claude turns, model requests for the tool loop and LangChain, or Codex wall time (`wall_secs`). The step budget, not the cap, is what a run is for.
- **Codex has no cost cap**, only the wall time; its cost is recorded as 0 with `cost_basis = "subscription"`.
- **A frozen experiment needs a refreeze after any `scripts/stage_c` change** (the code is pinned), including this one.
- **The tool loop supports `openrouter` and `local` only** (no price table yet for the other providers); OpenRouter BYOK is unsupported.
- **An open model on the built-in tool loop against Claude is two experiments** (mixed transports are refused), compared in MLflow. Through `langchain` it can be one.
- **A note method or probe that calls the model works with every connector.** The rule is what a launcher can do (`calls` in `experiment.CONNECTORS`), not whose model it is.
- **An agent session's commit hook may scan the directory the session started in,** not the repository being committed, and refuse a commit for files that have nothing to do with it. Commit the manifest folder with `git -C <folder>` from a session started in that folder, or from a plain terminal.
- **No commit hook** (G5, Task 5.6): built on purpose later.

## Where things live

| Thing | Place |
|---|---|
| The databases (run store and experiment records) | `<workspace>/gruesight.db` (runs) and `<workspace>/experiments.db` (experiments, ledger, seals) |
| Run locks | `<workspace>/locks/<run id>.lock` |
| The relay's lock and log | `<exp>/relay.lock` (one relay per experiment), `<exp>/relay.log` (its stderr, appended) |
| An experiment's folder | `<workspace>/experiments/<game>/<name>/` |
| Pinned binary, with its `sha256` and `commit` | `<exp>/bin/` |
| Notebooks: chain, reader copies, per run before and after (the chain notebooks are written from the database) | `<exp>/notebooks/` |
| Per-run scratch (run config, fork and adapter logs, export) and the plan | `<exp>/scratch/` |
| Paid model calls of note methods and probes | `<exp>/calls/<run id>.<kind>.jsonl` |
| Unrecorded sessions and refused rows | `<exp>/rejected.jsonl` |
| `status.json`, `records.jsonl` | `<exp>/` |
| `freeze.json`, `rehearsal.json`, `plumbing.json` | beside the manifest (commit them) |
| A game's run | `<game>/runs/<name>/`: `run.id` (the database row's id), the projection files, and for a relay run `cycle/` (`prompt.txt`, `claude.json`, `claude.err`, `surface.json`, `daemon-*.log`, `close.log`, `export.log`, `replay.log`, `leak.json`, `ingest.log`, `trace-check.json`) and `private/` |
| A planned run's directory name | `<checkpoint directory>-<name>-<arm>-<index, 3 digits>` |

The database is the record; a run directory is a copy rebuilt from it ([gruesight reference](https://github.com/vshikhar95/gruesight/blob/main/docs/reference.md#workspace-and-run-store)).
