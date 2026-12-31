# Planner-guided controller practice

This implements the first practice experiment in the [planner–executor brief](../../docs/planner-executor-research.md). One executor version is frozen at a time. A practice planner sees the executor's own failed transitions, proposes a parameter change, and cites the run and tick for every example it uses. Validation decides whether to promote it. The held-out comparisons use the same checkpoints, planner implementation and empty notebook for each version.

Measured results and replay archive (not published)

## Run it

From a clean checkout, with Rust, Python 3.11+ and Node 18+ installed, run the following. Pick a fresh output directory for each experiment. `target/` is already ignored by Git.

```sh
cargo build --release --locked
python3 experiments/controller-practice/practice.py \
  --playtrace target/release/playtrace --out target/practice-offline
```

The offline proposer learns a jump trigger from the observed distance to water immediately before falls. To have a pretrained planner propose the update and drive the final transfer attempt, use an installed Ollama model that supports structured JSON. Supply its exact local tag.

```sh
python3 experiments/controller-practice/practice.py \
  --playtrace target/release/playtrace --out target/practice-local \
  --proposer experiments/controller-practice/ollama_proposer.py \
  --transfer-planner experiments/controller-practice/ollama_proposer.py \
  --model qwen3-coder:30b
```

The local connector uses the loopback interface. The practice runner passes a small environment to game and player processes. Neither command needs a provider key. The model gets observed screens, actions and outcomes. Its only update is a bounded integer in a JSON reply. The executor executes ordinary controller inputs.

To continue practice, add `--previous target/practice-offline` and use a new `--out`. The next round checks the selected parameter and controller digests, starts from the promoted version, and carries forward the prior evaluation-family exclusions. A round with no observed falls keeps the skill. Use a new plan with fresh level families to measure additional transfer.

## Read a result

- `freeze.json` and `plan.toml` identify the binary, Python runtime, plugin sources, observation channels, notebook condition, level families, seeds and budgets. The runner copies both player programs into the experiment. Each row records the pinned game commit, parent checkpoint hash, controller version and the tick at which the version began controlling the fork.
- `training.json` has the observed screen, planner goal, previous holds, applied buttons and engine outcomes for training-fork decisions. `proposal.json` cites evidence and identifies the source of supervision. `baseline.json` and `candidate.json` preserve both controller versions.
- `promotion.json` is written before opening test checkpoints. Promotion requires more broad-goal validation wins and no paired regression under either goal style. When validation rejects a change, subsequent deployment uses the previous version.
- `results.json` collects replay-verified scores for each named fork. The fork directories retain inputs, hashes, events and planner and executor configuration. Use `playtrace score RUN --game sdk/js --goal lit --progress collected --budget-ticks 40` to recheck a row, and `playtrace project RUN gameplay --game sdk/js` to inspect play.

The reference controller knows how to move toward either of two visible waypoints. It starts with zero jump anticipation. The fine planner specifies the buttons on each decision and asks to review one tick later. The broad planner chooses a waypoint and revises it when the visible objective changes. Both use the same eight decisions per game second. A controller instruction is one requested button hold in the fine planner's output. A waypoint has zero such instructions. This operational definition belongs to this experiment.

Each checkpoint has one recorded idle tick, then every policy gets 40 ticks. Game events through the fork tick belong to its parent. A decision at the fork tick supplies the first child input. Score counts end at the earliest of the first matching goal, the budget or the end of the recording. Game events at that last tick count. Planner calls include the initial assignment and failed calls. `planner_errors` distinguishes failures, and `planner_intervals` gives the milestone count before each subsequent call. Decision latency includes local process launch. It measures the plugin invocation as deployed.

## Use another game or model

Use `--plan your-plan.toml` and optionally `--game GAME`. The plan names the goal and progress event, cadence and budget in ticks, a checkpoint prefix, baseline parameters, and disjoint training, validation, test and optional transfer level families. Each case supplies a seed and optionally a named game start. Family labels must capture genuinely related layouts or common ancestors. The runner rejects duplicate start/seed pairs and families assigned to more than one split. It expects a clean pinned game build.

The example plugin accepts `policy VERSION.json INPUT.json OUTPUT.json`, `fine INPUT.json OUTPUT.json` and `broad INPUT.json OUTPUT.json`. Each uses the normal autoplay input/output contract. Replace it with a self-contained Python plugin implementing the same roles to swap in an executor model, teacher or different skill family. The update plugin accepts `propose TRAINING.json PROPOSAL.json` and returns `parameters`, a supervision label and training run/tick citations. Include a model or checkpoint digest when using learned weights. To compare notebook-only or imitation treatments, set up separate arms with the existing notebook and permission-aware imitation export. Keep those supervision sources identifiable. This included experiment measures controller-rule practice with memory off.

The behavioral result concerns this short platformer, its exposed HUD and a one-parameter skill. Each layout family contributes very few attempts. Use more independently designed levels and repeated model calls for a model ranking or a claim about learning across games.
