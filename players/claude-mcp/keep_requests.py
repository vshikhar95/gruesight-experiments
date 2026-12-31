"""Helper of run-child.sh (stdlib only): keep every request Claude Code sent to the model, in <launch folder>/requests.jsonl.

Claude Code writes each request and reply to its own file (OTEL_LOG_RAW_API_BODIES=file:<launch folder>/raw). Every request repeats the whole conversation, so those files
grow with the square of the game's length, and each names the account and the device. This helper moves them into one file and deletes them:

  {"id", "time", "source", "base", "same_messages", "messages", "changed", "gone", "response"}

`base` is the line (from 0) this request builds on, or null. The request's messages are the first `same_messages` of the base's messages, then `messages`; its other fields are
the base's, with `changed` put in and `gone` taken out. `rebuild(path)` does that. Left out: `metadata` (account, device and session ids). The signed-in account's email
and ids are replaced wherever they stand. Headers, and so any login token, are never in Claude Code's files.

usage: keep_requests.py watch DIR PID   follow the launcher's process (this one's parent, which becomes claude) until it ends, however it ends
       keep_requests.py now             the SessionEnd hook: finish $PLAYTRACE_REQUESTS before claude exits, so that the run is complete when the launcher returns
"""
import fcntl
import json
import os
import shutil
import sys
import time

POLL_SECS = 2


def rebuild(path):
    """The requests of a requests.jsonl, whole again, in order."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if "unreadable" in r:
                out.append(None)
                continue
            base = out[r["base"]] if r["base"] is not None else {"messages": []}
            body = {k: v for k, v in base.items() if k not in r["gone"]}
            body.update(r["changed"])
            body["messages"] = base["messages"][:r["same_messages"]] + r["messages"]
            out.append(body)
    return out


def account_words():
    """What names the signed-in account, as it would stand inside a JSON string."""
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
    try:
        with open(os.path.join(home, ".claude.json"), encoding="utf-8") as f:
            who = json.load(f).get("oauthAccount") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    names = {"emailAddress": "<account email>", "accountUuid": "<account id>", "organizationUuid": "<organization id>"}
    return {json.dumps(who[k])[1:-1]: v for k, v in names.items() if isinstance(who.get(k), str) and len(who[k]) > 4}


def load(path, words):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for word, instead in words.items():
        text = text.replace(word, instead)
    return json.loads(text)


def waiting(raw, last):
    """The requests whose files are complete, oldest first: (id, time, source, request file, reply file). `last` adds those that never got a reply."""
    found, listed = [], set()
    try:
        with open(os.path.join(raw, "index.jsonl"), encoding="utf-8") as f:
            for line in f:
                if line.endswith("\n"):
                    r = json.loads(line)
                    listed.add(r.get("request_file"))
                    found.append((r.get("timestamp"), r.get("query_source"), r.get("request_file"), r.get("response_file")))
    except FileNotFoundError:
        pass
    if last:
        rest = [n for n in os.listdir(raw) if n.endswith(".request.json") and n not in listed]
        found += [(None, None, n, None) for n in sorted(rest, key=lambda n: os.stat(os.path.join(raw, n)).st_mtime)]
    return [(q.split(".")[0], t, s, os.path.join(raw, q), a and os.path.join(raw, a)) for t, s, q, a in found if q and os.path.exists(os.path.join(raw, q))]


def fold(folder, last):
    raw, kept = os.path.join(folder, "raw"), os.path.join(folder, "requests.jsonl")
    try:
        lock = os.open(raw, os.O_RDONLY)
    except FileNotFoundError:
        return
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not os.path.isdir(raw):   # the other one finished while this one waited
            return
        new = waiting(raw, last)
        if new:
            lines, bodies = [], []
            if os.path.exists(kept):
                with open(kept, encoding="utf-8") as f:
                    lines = [json.loads(line) for line in f]
                bodies = rebuild(kept)
            done, newest = {r["id"] for r in lines}, {r.get("source"): i for i, r in enumerate(lines) if "unreadable" not in r}
            words = account_words()
            for id_, at, source, request, reply in new:
                if id_ not in done:
                    row = {"id": id_, "time": at, "source": source}
                    try:
                        body = load(request, words)
                        body.pop("metadata", None)
                        messages = body.setdefault("messages", [])
                    except (ValueError, AttributeError) as e:   # cut off while it was being written
                        row["unreadable"], body = str(e), None
                    if body is not None:
                        base = newest.get(source)
                        old = bodies[base] if base is not None else {"messages": []}
                        same = 0
                        while same < min(len(messages), len(old["messages"])) and messages[same] == old["messages"][same]:
                            same += 1
                        try:
                            answer = load(reply, words) if reply else None
                        except (OSError, ValueError):
                            answer = None
                        row.update(base=base, same_messages=same, messages=messages[same:], changed={k: v for k, v in body.items() if k != "messages" and (k not in old or old[k] != v)},
                                   gone=[k for k in old if k not in body], response=answer)
                        newest[source] = len(bodies)
                    with open(kept, "a", encoding="utf-8") as f:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    bodies.append(body)
                for f in (request, reply):
                    if f and os.path.exists(f):
                        os.remove(f)
        if last:
            shutil.rmtree(raw, ignore_errors=True)
    finally:
        os.close(lock)


def watch(folder, parent):
    if os.getpgrp() != os.getpid():
        os.setsid()   # a kill of the launcher's process group must not leave the raw files behind
    os.closerange(3, 256)   # nothing the launcher holds (a lock, a key's pipe) may stay open through this process
    os.chdir("/")
    while os.getppid() == parent and os.path.isdir(os.path.join(folder, "raw")):
        try:
            fold(folder, last=False)
        except (OSError, ValueError):
            pass   # tried again next time
        time.sleep(POLL_SECS)
    fold(folder, last=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["watch"] and len(sys.argv) == 4:
        watch(sys.argv[2], int(sys.argv[3]))
    elif sys.argv[1:] == ["now"]:
        if os.environ.get("PLAYTRACE_REQUESTS"):
            fold(os.environ["PLAYTRACE_REQUESTS"], last=True)
    else:
        sys.exit(__doc__)
