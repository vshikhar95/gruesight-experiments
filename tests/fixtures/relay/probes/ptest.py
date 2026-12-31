#!/usr/bin/env python3
"""The test probe's command: asks the harness for the recap (a harness tool, not a model call) and reports ok. usage: ptest.py <input.json> <output.json>"""
import json, subprocess, sys

inp = json.load(open(sys.argv[1]))
subprocess.run(inp["tools"]["recap"], capture_output=True)   # the result does not matter: the probe's own claim is only that it ran
json.dump({"ok": True, "failure": "none"}, open(sys.argv[2], "w"))
