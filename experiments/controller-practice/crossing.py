"""Reference planner, reactive executor and practice proposer. Each only reads its input JSON."""
import json
import re
import sys
from pathlib import Path


FETCH = "Retrieve the lantern."
RETURN = "Carry the lantern to the beacon."


def waypoint(text):
    return RETURN if "Lantern: in hand" in text else FETCH


def view(text, goal):
    position, pose, lo, hi = re.search(r"Position (\d+) \(([^)]+)\) \| Water (\d+)\.\.(\d+)", text).groups()
    target = re.search(r"Beacon: unlit, ([^\n]+)" if goal == RETURN else r"Lantern: ([^|]+) \|", text)[1].strip()
    direction = target.split()[-1]
    distance = int(lo) - int(position) if direction == "right" else int(position) - int(hi)
    return direction, distance, pose == "on ground"


def controls(text, lead, goal):
    if "Crossing complete!" in text:
        return []
    direction, distance, grounded = view(text, goal)
    held = [direction] if direction in ("left", "right") else []
    if grounded and distance == lead:
        held.append("jump")
    return held


def propose(evidence):
    # Learn the trigger from the last visible screen before a fall. Each cited action is the
    # executor's own. No teacher trajectory, validation or held-out scene enters this update.
    failures = [row for row in evidence["examples"] if "fall" in row["outcome"]]
    if not failures:
        return {"parameters": evidence["baseline"], "evidence": [
            {"run": r["run"], "tick": r["tick"]} for r in evidence["examples"][-1:]],
            "supervision": "retain previous skill; no training fall observed"}
    distances = [view(row["observation"], row["goal"])[1] for row in failures]
    lead = max(set(distances), key=lambda n: (distances.count(n), -n))
    return {"parameters": {"jump_lead": lead}, "evidence": [{"run": row["run"], "tick": row["tick"]} for row in failures],
            "supervision": "own-play failure transitions"}


def main():
    role, *args = sys.argv[1:]
    inp, out = map(Path, args[-2:])
    data = json.loads(inp.read_text())
    if role == "propose":
        answer = propose(data)
    elif role == "policy":
        lead = json.loads(Path(args[0]).read_text())["jump_lead"]
        if data["goal"].startswith("Hold: "):
            buttons = data["goal"][6:].split()
        elif data["goal"] in (FETCH, RETURN):
            buttons = controls(data["observation"]["text"], lead, data["goal"])
        else:
            buttons = []
        answer = {"hold": {b: b in buttons for b in data["buttons"]}}
    elif role == "fine":
        text = data["observation"]["text"]
        buttons = controls(text, 1, waypoint(text))
        answer = {"goal": "Hold: " + " ".join(buttons), "controller_instructions": len(buttons), "review_after_ticks": 1}
    elif role == "broad":
        answer = {"goal": waypoint(data["observation"]["text"]), "controller_instructions": 0}
    else:
        raise ValueError(f"unknown role {role}")
    out.write_text(json.dumps(answer) + "\n")


if __name__ == "__main__":
    main()
