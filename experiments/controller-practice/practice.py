"""Paired planner-guided controller practice. Python 3.11+, local files and the gruesight CLI."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n")


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def splits(plan):
    seen, families = set(), {}
    for split in ["train", "validation", "test"] + (["transfer"] if "transfer" in plan else []):
        if not plan[split]:
            raise ValueError(f"empty {split} split")
        for case in plan[split]:
            key = case.get("start"), case["seed"]
            if key in seen or families.setdefault(case["family"], split) != split:
                raise ValueError(f"checkpoint or level family crosses splits: {case}")
            seen.add(key)
    budget, cadence = plan["budget_ticks"], plan["interval_ticks"]
    if not (type(budget) is int and type(cadence) is int and 0 < cadence <= budget and budget % cadence == 0):
        raise ValueError("budget_ticks must be a positive multiple of interval_ticks")


class Practice:
    def __init__(self, args):
        src = args.plan.resolve()
        self.p = tomllib.loads(src.read_text())
        splits(self.p)
        self.game = (args.game or src.parent / self.p["game"]).resolve()
        self.bin = Path(shutil.which(args.gruesight) or args.gruesight).resolve(strict=True)
        self.out = args.out.resolve()
        self.out.mkdir(parents=True, exist_ok=False)
        self.env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "GRUESIGHT_CACHE") if k in os.environ}
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.plugin = self.out / "player.py"
        self.proposer = self.out / "proposer.py"
        self.transfer_planner = self.out / "transfer_planner.py" if args.transfer_planner else None
        if self.transfer_planner:
            shutil.copyfile(args.transfer_planner, self.transfer_planner)
        shutil.copyfile(src, self.out / "plan.toml")
        shutil.copyfile(src.parent / self.p["plugin"], self.plugin)
        shutil.copyfile(args.proposer or src.parent / self.p["proposer"], self.proposer)
        if args.model:
            self.env["GRUESIGHT_PRACTICE_MODEL"] = args.model
        self.parents = {}
        self.rows = []
        self.freeze = {"schema": "gruesight.practice/1", "plan_sha256": digest(src), "player_sha256": digest(self.plugin),
                       "proposer_sha256": digest(self.proposer), "binary_sha256": digest(self.bin),
                       "python": sys.version, "runtime": platform.platform(), "observation": "blind/strict, facts=none",
                       "notebook": "off", "reaction_ticks": 0, "proposer_model": args.model,
                       "transfer_planner_sha256": digest(self.transfer_planner) if self.transfer_planner else None,
                       "promotion_rule": "more broad-goal validation wins, no paired regression in either style"}
        self.initial = self.p["baseline"]
        # A later round reads only the previous promotion and its selected parameters.
        # Carry forward validation/test exclusions so evaluation layouts cannot become practice data.
        reserved = {"families": [], "cases": []}
        if args.previous:
            prior = read(args.previous / "promotion.json")
            selected = prior["selected_version"]
            if selected not in ("candidate", "baseline"):
                raise ValueError("unrecognized promoted version")
            path = args.previous / (selected + ".json")
            if (digest(path) != prior["selected_parameters_sha256"] or
                    digest(self.plugin) != prior["player_sha256"]):
                raise ValueError("previous parameters or controller implementation changed")
            self.initial = read(path)
            reserved = prior["reserved"]
            for case in self.p["train"]:
                if case["family"] in reserved["families"] or [case.get("start"), case["seed"]] in reserved["cases"]:
                    raise ValueError("prior evaluation case or family cannot become training data")
            self.freeze["previous_promotion_sha256"] = digest(args.previous / "promotion.json")
        for group in ("validation", "test", "transfer"):
            for case in self.p.get(group, []):
                key = [case.get("start"), case["seed"]]
                if key not in reserved["cases"]:
                    reserved["cases"].append(key)
                if case["family"] not in reserved["families"]:
                    reserved["families"].append(case["family"])
        self.reserved = reserved
        write(self.out / "freeze.json", self.freeze)

    def pt(self, *argv):
        result = subprocess.run([self.bin, *map(str, argv)], env=self.env, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f"gruesight {argv[0]} failed: {result.stderr[-1800:]}")
        return result.stdout

    def version(self, name, parameters):
        path = self.out / f"{name}.json"
        write(path, parameters)
        return path

    def checkpoint(self, split, case):
        key = case.get("start"), case["seed"]
        if key not in self.parents:
            start = ["--start", case["start"]] if case.get("start") else []
            output = self.pt("new", self.game, "--seed", case["seed"], "--strict", "--mode", "blind", "--facts", "none", *start)
            parent = Path(output.splitlines()[0].removeprefix("run ")).resolve()
            with (parent / "trace.jsonl").open() as trace:
                header = json.loads(trace.readline())
            if not header.get("build") or header["build"].get("snapshot"):
                raise ValueError("practice needs a clean, committed game build to pin every fork")
            if self.parents and header["build"]["commit"] != next(iter(self.parents.values()))[3]:
                raise ValueError("game build changed during practice")
            self.pt("act", parent, self.p["prefix"])
            self.pt("act", parent, "quit")
            last_hash = json.loads((parent / "hashes.jsonl").read_text().splitlines()[-1])
            identity = (header["start"], header["seed"])
            if any(p[4] == identity for p in self.parents.values()):
                raise ValueError(f"two cases resolve to the same checkpoint: {identity}")
            self.parents[key] = parent, last_hash, header["tick_rate"], header["build"]["commit"], identity
        return self.parents[key]

    def attempt(self, split, case, version, style):
        parent, checkpoint, rate, build, _ = self.checkpoint(split, case)
        name = f"{split}-{len(self.rows):03d}-{style}-{version.stem}"
        run = self.out / name
        tick = checkpoint["tick"]
        self.pt("fork", parent, "--at", tick, "--out", run)
        version_id = hashlib.sha256((digest(self.plugin) + ":" + digest(version)).encode()).hexdigest()
        config = run / "pair.toml"
        planner = self.transfer_planner if split == "transfer" and self.transfer_planner else self.plugin
        planner_id = self.env.get("GRUESIGHT_PRACTICE_MODEL") if planner == self.transfer_planner else None
        roles = [("policies.executor", self.plugin, ["policy", str(version)], version_id),
                 ("planners.guide", planner, [style], planner_id or digest(planner))]
        config.write_text("".join(f"[{role}]\ncmd = {json.dumps([sys.executable, str(script), *params])}\n"
                                  f"model = {json.dumps(revision)}\n" for role, script, params, revision in roles))
        budget = self.p["budget_ticks"]
        self.pt("autoplay", run, "--game", self.game, "--policy", "executor", "--planner", "guide", "--plugins", config,
                "--reaction", "0", "--interval", self.p["interval_ticks"] / rate, "--max-time", budget / rate,
                "--planner-every", "0", "--planner-on", "objective", "--summarize-at", sys.maxsize)
        self.pt("act", run, "--game", self.game, "quit")
        score = json.loads(self.pt("score", run, "--game", self.game, "--goal", self.p["goal"], "--progress", self.p["progress"],
                                   "--budget-ticks", budget))
        if score["verified_ticks"] != tick + budget or score["invalid_or_failed_decisions"] or score["planner_errors"]:
            raise ValueError(f"incomplete or unreliable attempt {name}: {score}")
        row = {"split": split, "case": case, "checkpoint": parent.name, "checkpoint_hash": checkpoint, "build": build,
               "version": version.stem, "executor_sha256": version_id, "effective_from_tick": tick,
               "style": style, "planner_sha256": digest(planner), "planner_model": planner_id, "score": score}
        self.rows.append(row)
        write(run / "score.json", row)
        return run, row

    def run(self):
        baseline = self.version("baseline", self.initial)
        examples = []
        for case in self.p["train"]:
            run, row = self.attempt("train", case, baseline, "broad")
            export = run / "examples"
            self.pt("export-imitation", run, "--game", self.game, "--out", export)
            for line in (export / "examples.jsonl").read_text().splitlines():
                ex = json.loads(line)
                if ex["tick"] >= row["effective_from_tick"] and ex["source"] == "autoplay":
                    examples.append({"run": run.name, "tick": ex["tick"], "goal": ex["goal"], "observation": ex["observation"]["text"],
                                     "held_before": ex["held_before"], "buttons": ex["buttons"], "outcome": ex["outcome"]})
        evidence = self.out / "training.json"
        write(evidence, {"baseline": read(baseline), "examples": examples})
        proposal = self.out / "proposal.json"
        subprocess.run([sys.executable, self.proposer, "propose", evidence, proposal], env=self.env, check=True)
        update = read(proposal)
        known = {(ex["run"], ex["tick"]) for ex in examples}
        if not update.get("evidence") or not all((r["run"], r["tick"]) in known for r in update["evidence"]):
            raise ValueError("proposed update must cite its own training transitions")
        candidate = self.version("candidate", update["parameters"])
        for case in self.p["validation"]:
            for style in ("fine", "broad"):
                for version in (baseline, candidate):
                    self.attempt("validation", case, version, style)
        def wins(version, style):
            return [r["score"]["reached"] for r in self.rows if r["split"] == "validation"
                    and r["style"] == style and r["version"] == version.stem]
        promoted = (sum(wins(candidate, "broad")) > sum(wins(baseline, "broad"))
                    and all(all(new >= old for new, old in zip(wins(candidate, style), wins(baseline, style), strict=True))
                            for style in ("fine", "broad")))
        selected = candidate if promoted else baseline
        write(self.out / "promotion.json", {"promoted": promoted, "selected_version": selected.stem,
              "selected_parameters_sha256": digest(selected), "player_sha256": digest(self.plugin), "reserved": self.reserved,
              "training_sha256": digest(evidence), "proposal_sha256": digest(proposal), "validation_runs":
              [r["score"]["run"] for r in self.rows if r["split"] == "validation"]})
        # Freeze promotion before opening test checkpoints. A rejected version is never deployed on test.
        for case in self.p["test"]:
            for style in ("fine", "broad"):
                for version in dict.fromkeys([baseline, selected]):
                    self.attempt("test", case, version, style)
        for case in self.p.get("transfer", []):
            for version in dict.fromkeys([baseline, selected]):
                self.attempt("transfer", case, version, "broad")
        write(self.out / "results.json", {"freeze": self.freeze, "promoted": promoted, "attempts": self.rows})
        print(f"{len(self.rows)} replay-verified attempts. Selected {selected.stem}. Results in {self.out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=HERE / "plan.toml")
    parser.add_argument("--previous", type=Path, help="start a new practice round from the previous promotion")
    parser.add_argument("--game", type=Path)
    parser.add_argument("--gruesight", default="gruesight")
    parser.add_argument("--out", type=Path, required=True, help="new directory for the frozen plan, forked runs and scores")
    parser.add_argument("--proposer", type=Path, help="override the plan's update plugin")
    parser.add_argument("--model", help="model name passed to the update plugin")
    parser.add_argument("--transfer-planner", type=Path, help="use this fresh planner on the separate transfer split")
    Practice(parser.parse_args()).run()
