#!/usr/bin/env python3
"""Build a masked copy of raw recordings, ready to review before a dataset upload.

Nothing is uploaded and the sources are never written to. Only files on the allow
list are copied. Local user folders in paths are replaced. The build fails if a
key, an email address, a home path or a forbidden word is left, or if masking
would change a file that holds inputs or state hashes.

    python3 scripts/build_recordings_dataset.py --out /tmp/dataset \\
        --set slaytheweb=PATH/runs --set brogue-dungeons=PATH/a --set brogue-dungeons=PATH/b

See docs/recordings-dataset.md.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ALLOWED = {
    # what a run is replayed and read from
    "config.toml", "run.id", "inputs.jsonl", "hashes.jsonl", "trace.jsonl", "wall.jsonl",
    "steps.jsonl", "result.json",
    # what the player was told and answered
    "rules.txt", "prompt.txt", "player.md", "flags.txt", "surface.json", "player-output.txt",
    "transcript.jsonl", "log.jsonl", "config.json", "turns.jsonl", "claude-output.jsonl",
    "planner-input.json", "planner-output.json", "policy-input.json", "policy-output.json",
    # study tables
    "games.jsonl", "results.jsonl", "starts.jsonl", "positions.jsonl", "practice-walks.jsonl",
    "98-walks.jsonl", "script.jsonl", "decide-pilot.jsonl", "score.txt", "relay.log",
}
ALLOWED_PATTERNS = (r"(answers|decide|games)-[^/]+\.jsonl", r"(text|screenshot)\.(txt|toml)")
# Masking must never touch these: a replay is checked against them.
BYTE_IDENTICAL = {"inputs.jsonl", "hashes.jsonl", "run.id"}
OWNER_RUN = re.compile(r"(^|-)person(-|$)")

MASKS = (
    (re.compile(r"/(Users|home)/[A-Za-z0-9._-]+"), r"/\1/user"),
    (re.compile(r"/private/tmp/claude-\d+/"), "/tmp/claude/"),
    # Claude Code names its project folders after a path: -Users-<name>-dev-...
    (re.compile(r"(?<=[/\s\"])-(Users|home)-[A-Za-z0-9._]+(?=[-/\"])"), r"-\1-user"),
)
LEAKS = {
    "home path": re.compile(r"(?:/(?:Users|home)/|[/\s\"]-(?:Users|home)-)(?!user\b)[A-Za-z0-9._-]+"),
    # any lower-case or upper-case domain ending; game maps such as "..@SS.SSRSSS" have no letter
    # or digit before the "@"
    "email": re.compile(
        r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"
    ),
    "key": re.compile(
        r"\bsk-(?:(?:or-v1|ant|proj|svcacct|admin)-[A-Za-z0-9_-]{8,}|[A-Za-z0-9]{32,})|nvapi-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{20,}"
        r"|hf_[A-Za-z0-9]{20,}|Bearer [A-Za-z0-9._-]{16,}"
    ),
}


def allowed(name: str) -> bool:
    return name in ALLOWED or any(re.fullmatch(p, name) for p in ALLOWED_PATTERNS)


def is_owner(path: Path) -> bool:
    """A person's own game: by folder name, or by the recorder's marker."""
    return any(
        OWNER_RUN.search(parent.name) or (parent / "human.json").exists()
        for parent in path.parents
        if parent.name
    )


def filter_claude_output(text: str) -> str:
    """Keep the conversation and the result; drop the local setup and opaque signatures."""
    kept = []
    for line in text.splitlines():
        event = json.loads(line)
        if event.get("type") not in ("assistant", "user", "result"):
            continue
        content = (event.get("message") or {}).get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    block.pop("signature", None)
        kept.append(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
    return "".join(line + "\n" for line in kept)


def drop_person_rows(text: str) -> str:
    return "".join(
        line
        for line in text.splitlines(keepends=True)
        if not line.strip() or json.loads(line).get("player") not in ("person", "human")
    )


def mask(text: str) -> str:
    for pattern, replacement in MASKS:
        text = pattern.sub(replacement, text)
    return text


def build(sets, out: Path, owner_games: bool = False, forbid=(), exclude=()):
    """Return (manifest entries, problems). `sets` is a list of (name, source folder)."""
    forbidden = [re.compile(re.escape(word), re.IGNORECASE) for word in forbid]
    written: dict[str, str] = {}
    problems: list[str] = []
    for name, source in sets:
        source = Path(source)
        files = [source] if source.is_file() else sorted(p for p in source.rglob("*") if p.is_file())
        root = source.parent if source.is_file() else source
        for path in files:
            if path.is_symlink() or not allowed(path.name):
                continue
            rel = path.relative_to(root)
            if not owner_games and is_owner(path):
                continue
            if any(re.search(pattern, f"{name}/{rel.as_posix()}") for pattern in exclude):
                continue
            original = path.read_bytes()
            try:
                text = original.decode("utf-8")
            except UnicodeDecodeError:
                problems.append(f"not text: {name}/{rel}")
                continue
            if path.name == "claude-output.jsonl":
                text = filter_claude_output(text)
            if path.name == "games.jsonl" and not owner_games:
                text = drop_person_rows(text)
            data = mask(text).encode("utf-8")
            target = f"{name}/{rel.as_posix()}"
            if path.name in BYTE_IDENTICAL and data != original:
                problems.append(f"masking would change {target}")
                continue
            # games.jsonl lists the runs of one source, so sources of one set are joined
            if target in written:
                before = (out / target).read_bytes()
                if path.name == "games.jsonl":
                    if before and not before.endswith(b"\n"):
                        before += b"\n"
                    data = before + b"".join(
                        line for line in data.splitlines(keepends=True) if line not in before
                    )
                elif data != before:
                    problems.append(f"two sources differ: {target}")
                    continue
            for kind, pattern in LEAKS.items():
                if pattern.search(data.decode("utf-8")) or pattern.search(target):
                    problems.append(f"{kind} left in {target}")
            for pattern in forbidden:
                if pattern.search(data.decode("utf-8")) or pattern.search(target):
                    problems.append(f"forbidden word left in {target}")
            (out / target).parent.mkdir(parents=True, exist_ok=True)
            (out / target).write_bytes(data)
            written[target] = hashlib.sha256(data).hexdigest()
    manifest = [
        {"path": target, "bytes": (out / target).stat().st_size, "sha256": digest}
        for target, digest in sorted(written.items())
    ]
    return manifest, problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="a folder that does not exist yet")
    parser.add_argument(
        "--set", action="append", required=True, metavar="NAME=PATH", dest="sets",
        help="a folder or file to copy under NAME; repeat as needed",
    )
    parser.add_argument("--owner-games", action="store_true", help="include people's own games")
    parser.add_argument(
        "--forbid", action="append", default=[], metavar="WORD",
        help="fail if WORD is left anywhere; pass private names here, not in the repository",
    )
    parser.add_argument(
        "--exclude", action="append", default=[], metavar="REGEX",
        help="leave out files whose path in the dataset matches, such as runs that may not be shared",
    )
    args = parser.parse_args(argv)
    sets = []
    for item in args.sets:
        name, sep, source = item.partition("=")
        if not sep or not re.fullmatch(r"[a-z0-9-]+", name) or not Path(source).exists():
            parser.error(f"bad --set {item!r}")
        sets.append((name, source))
    if args.out.exists():
        parser.error(f"{args.out} already exists")
    args.out.mkdir(parents=True)
    manifest, problems = build(sets, args.out, args.owner_games, args.forbid, args.exclude)
    (args.out / "manifest.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in manifest))
    total = sum(entry["bytes"] for entry in manifest)
    print(f"{len(manifest)} files, {total / 1e6:.1f} MB in {args.out}")
    for problem in sorted(set(problems)):
        print(problem, file=sys.stderr)
    if problems:
        print("NOT safe to upload", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
