"""Helper of run-child.sh (stdlib only): the Codex session file (rollout-*.jsonl) across calls that each get a fresh CODEX_HOME.
session.py restore RUN RECORD SID CODEX_HOME   put the session together again in CODEX_HOME, from <run>/cycle/codex and what later calls added to it
session.py keep RECORD CODEX_HOME              copy to RECORD what this call added, as rollout-NNN-<the file's own name>: all of a new session's file, or after `restore`
                                               its first line (it names the Codex version) and the lines behind the restored ones, so that no reader counts the play's calls again"""
import glob
import os
import re
import shutil
import sys


def parts(run, record, sid):
    """The session's file and the parts added later, oldest first: the play's, the note method's when a probe asks after them, and this record's own (a second call)."""
    out = []
    for d in dict.fromkeys(os.path.realpath(p) for p in (run + "/cycle/codex", run + "/cycle/note", record)):
        out += sorted(glob.glob(glob.escape(d) + "/rollout-*%s*.jsonl" % glob.escape(sid)))
    return out


def restore(run, record, sid, home):
    if not re.fullmatch(r"[0-9A-Za-z-]+", sid):
        raise SystemExit("session.py: %r is not a session id" % sid)
    files = parts(run, record, sid)
    if not files or os.path.dirname(files[0]) != os.path.realpath(run + "/cycle/codex"):
        raise SystemExit("session.py: %s is not this run's session: no rollout of it in %s/cycle/codex" % (sid, run))
    name = os.path.basename(files[0])
    day = re.match(r"rollout-(\d{4})-(\d\d)-(\d\d)T", name)
    if not day:
        raise SystemExit("session.py: %s: no date in the name, so its place in CODEX_HOME is not known" % name)
    to = os.path.join(home, "sessions", *day.groups())
    os.makedirs(to)
    with open(os.path.join(to, name), "wb") as out:
        for i, f in enumerate(files):
            with open(f, "rb") as part:
                if i:
                    part.readline()   # the first line of a part repeats the session's
                shutil.copyfileobj(part, out)
    shutil.copyfile(os.path.join(to, name), os.path.join(home, "restored"))


def keep(record, home):
    n = len(glob.glob(glob.escape(record) + "/rollout-*.jsonl"))
    before = b""
    if os.path.exists(home + "/restored"):
        with open(home + "/restored", "rb") as f:
            before = f.read()
    for f in sorted(glob.glob(glob.escape(home) + "/sessions/**/rollout-*.jsonl", recursive=True)):
        with open(f, "rb") as s:
            text = s.read()
        if before and text.startswith(before):   # else Codex rewrote the file: all of it is kept, and the trace check then finds the play's calls in it
            text = before[:before.index(b"\n") + 1] + text[len(before):]
        n += 1
        with open(os.path.join(record, "rollout-%03d-%s" % (n, os.path.basename(f)[len("rollout-"):])), "wb") as out:
            out.write(text)


if __name__ == "__main__":
    {"restore": restore, "keep": keep}[sys.argv[1]](*sys.argv[2:])
