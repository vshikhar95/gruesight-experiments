"""Ask an installed local planner to revise one controller parameter using training failures."""
import json
import os
import sys
import urllib.request
from pathlib import Path


def local(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request("http://127.0.0.1:11434" + path, data, {"Content-Type": "application/json"})
    # Never proxy game observations or forward provider credentials.
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=150) as response:
        return json.load(response)


def main():
    role, evidence_file, output = sys.argv[1:]
    evidence = json.loads(Path(evidence_file).read_text())
    model = os.environ["GRUESIGHT_PRACTICE_MODEL"]
    if role == "broad":
        # The model gets the same live observation as the frozen planner, plus the executor's
        # waypoint vocabulary. It can choose either goal on either side of the crossing.
        choices = ["Retrieve the lantern.", "Carry the lantern to the beacon."]
        schema = {"type": "object", "properties": {"goal": {"type": "string", "enum": choices}}, "required": ["goal"]}
        reply = local("/api/chat", {"model": model, "stream": False, "format": schema, "options": {"temperature": 0},
                     "messages": [{"role": "system", "content": "Choose the next waypoint for the executor from its two supported goals."},
                                  {"role": "user", "content": evidence["observation"]["text"]}]})
        goal = json.loads(reply["message"]["content"])["goal"]
        if goal not in choices:
            raise ValueError("unsupported waypoint")
        Path(output).write_text(json.dumps({"goal": goal, "controller_instructions": 0}) + "\n")
        return
    if role != "propose":
        raise ValueError(f"unknown role {role}")
    failures = [row for row in evidence["examples"] if "fall" in row["outcome"]]
    if not failures:
        Path(output).write_text(json.dumps({"parameters": evidence["baseline"], "evidence": [
            {"run": r["run"], "tick": r["tick"]} for r in evidence["examples"][-1:]],
            "supervision": "retain previous skill; no training fall observed"}) + "\n")
        return
    digest = next(m["digest"] for m in local("/api/tags")["models"] if m["name"] == model)
    schema = {"type": "object", "properties": {"jump_lead": {"type": "integer", "minimum": 0, "maximum": 4}},
              "required": ["jump_lead"], "additionalProperties": False}
    prompt = ("You are coaching a platform-game executor after practice. It walks toward its visible objective. "
              "Its single adjustable controller rule presses jump while grounded when the forward distance in cells "
              "to the first water cell equals jump_lead. Choose its next parameter from its own failed attempts. "
              "Use the observations before the failed actions. Return only the new parameter.")
    training = {"baseline": evidence["baseline"], "failures": failures[:6]}
    reply = local("/api/chat", {"model": model, "stream": False, "format": schema, "options": {"temperature": 0},
                "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": json.dumps(training)}]})
    lead = json.loads(reply["message"]["content"])["jump_lead"]
    if type(lead) is not int or not 0 <= lead <= 4:
        raise ValueError("invalid controller update")
    answer = {"parameters": {"jump_lead": lead}, "model": model, "model_digest": digest,
              "supervision": "local planner correction from own-play failure transitions",
              "evidence": [{"run": r["run"], "tick": r["tick"]} for r in training["failures"]]}
    Path(output).write_text(json.dumps(answer) + "\n")


if __name__ == "__main__":
    main()
