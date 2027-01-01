"""A stand-in for a model provider (stdlib only): an OpenAI-compatible server that answers from a script. Tests only.
usage: fake_model.py SCRIPT.json LOG.jsonl     prints its port, then serves until killed
SCRIPT: a list of replies, the last one repeated for ever. A reply is {"status": 429} or {"text": str, "calls": [[name, arguments], ...], "model": str|null, "cost": number}; string arguments are sent as they are.
A reply with "when" is given, whatever the turn, to a request whose last message holds that text.
LOG gets one line per request: {"auth": ..., "body": ...}."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

script, n = json.load(open(sys.argv[1])), 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        global n
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with open(sys.argv[2], "a") as f:
            f.write(json.dumps({"auth": self.headers.get("Authorization"), "body": body}) + "\n")
        last = json.dumps(body["messages"][-1])
        r = next((r for r in script if "when" in r and r["when"] in last), None)
        if r is None:
            turns = [r for r in script if "when" not in r]
            r = turns[min(n, len(turns) - 1)]
            n += 1
        if "status" in r:
            return self.reply(r["status"], {"error": {"message": "slow down"}})
        calls = [{"id": "call-%d-%d" % (len(body["messages"]), i), "type": "function", "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}} for i, (name, args) in enumerate(r.get("calls", []))]
        message = {"role": "assistant", "content": r.get("text"), "reasoning_content": "SECRET THOUGHT", **({"tool_calls": calls} if calls else {})}
        usage = None if ("usage" in r and r["usage"] is None) else {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12, **({"cost": r["cost"]} if "cost" in r else {})}
        out = {"id": "gen-%d" % n, "object": "chat.completion", "created": 0, "model": r.get("model", body["model"]), **({"usage": usage} if usage is not None else {}),
               "choices": [{"index": 0, "finish_reason": "tool_calls" if calls else "stop", "message": message}]}
        if out["model"] is None:
            del out["model"]
        self.reply(200, out)

    def reply(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_port, flush=True)
server.serve_forever()
