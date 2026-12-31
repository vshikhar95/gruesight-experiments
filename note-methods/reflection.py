#!/usr/bin/env python3
"""The `reflection` note method: resume the player's own session on the closed run and ask the reflect prompt; the player writes its notes with `save_note`.
usage: reflection.py <input.json> <output.json>   (the contract is note_method.py's docstring; the harness reads the cost, the models and the notes)"""
import json, subprocess, sys

PROMPT = "note-methods/reflection.txt"

inp = json.load(open(sys.argv[1]))
rc = subprocess.run(inp["tools"]["resume"] + [PROMPT, "reflect.json"]).returncode
json.dump({"ok": rc == 0, "failure": "none" if rc == 0 else "no_note"}, open(sys.argv[2], "w"))
