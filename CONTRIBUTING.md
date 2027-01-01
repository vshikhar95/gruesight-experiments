# Contributing

**Issues are welcome.** Bug reports in the experiment runner, methodology critiques, study ideas, and independent replications of published `reports/` all help. For a runner bug, please include `playtrace version --json`, the command and manifest you ran, and the relevant lines of `relay.log` or stderr.

For bugs in the core `playtrace` binary, wire protocol, or game adapters, please open an issue in [vshikhar95/playtrace](https://github.com/vshikhar95/playtrace/issues) instead.

**Pull requests from outside are not accepted for now.** One person runs this project and can't review them properly yet. If you have a fix or study proposal, open an issue describing it. You are free to fork the repository and change your copy.

## How this code is written

Almost all of the code and documentation is written by AI coding agents (Claude, Codex, and Antigravity). One person decides what gets built, what studies run, and what gets merged, but does not read every line. In place of full human line-by-line review, every change runs automated test suites (`pytest`, relay end-to-end tests, quickstart), cross-model review on most PRs, and deterministic replay verification on recorded study runs.

Treat `playtrace-experiments` as an early research tool: read the parts you rely on before spending API credits, and keep study workspaces outside git.
