#!/usr/bin/env python3
"""Hook: block a `gh` post to GitHub that does not say which agent wrote it (AGENTS.md).

Reads a pre-tool hook's JSON on stdin (Claude Code, Codex or Antigravity). It reads command text, not a shell:
a body built from variables or piped from another command is refused, and posts made without `gh` are not seen.
"""
import json
import re
import shlex
import sys
from pathlib import Path

# `Agent: tool / model` at the start of a line or of a quoted value.
LINE = re.compile(r"""(?:^|["'=])Agent: [^\n"'/]+ / [^\n"']+""", re.M)
POST = re.compile(r"\bgh\s+(?:issue\s+(?:create|comment)|pr\s+(?:create|comment|review))\b")
EDIT = re.compile(r"\bgh\s+(?:issue|pr)\s+edit\b[^\n]*(?:--body|\s-b\s|\s-F\s)")
API = re.compile(r"\bgh\s+api\b[^\n]*\b(?:issues|pulls)\b")
API_BODY = re.compile(r"""(?:-f|-F|--field|--raw-field)[\s=]+["']?body=|--input\b""")
REASON = ("Start the body with `Agent: <tool> / <model>` (see AGENTS.md). "
          "Write it in the command itself or in a body file that already exists.")


def body_files(command, cwd):
    """The text of every file the command takes a body from."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    out = []
    for i, word in enumerate(words):
        following = words[i + 1] if i + 1 < len(words) else ""
        if word in ("--body-file", "--input") or (word == "-F" and "=" not in following):
            name = following
        elif word.startswith(("--body-file=", "--input=")):
            name = word.split("=", 1)[1]
        elif "body=@" in word:
            name = word.split("body=@", 1)[1]
        else:
            continue
        try:
            text = (Path(cwd) / name).read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if name.endswith(".json"):
            try:
                text = str(json.loads(text).get("body", ""))
            except (ValueError, AttributeError):
                pass
        out.append(text)
    return out


def refusal(command, cwd="."):
    """Why the command may not run, or None."""
    posts = POST.search(command) or EDIT.search(command) or (API.search(command) and API_BODY.search(command))
    if not posts or LINE.search(command) or any(LINE.search(t) for t in body_files(command, cwd)):
        return None
    return REASON


def main():
    event = json.load(sys.stdin)
    call = event.get("toolCall")   # Antigravity; Claude Code and Codex send `tool_input`
    args = call.get("args", {}) if call else event.get("tool_input", {})
    command = args.get("CommandLine" if call else "command", "")
    why = refusal(command, args.get("Cwd") or event.get("cwd") or ".")
    if call:   # Antigravity reads the answer from stdout
        print(json.dumps({"decision": "deny", "reason": why} if why else {}))
    elif why:   # Claude Code and Codex block on exit 2 and show stderr to the model
        print(why, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
