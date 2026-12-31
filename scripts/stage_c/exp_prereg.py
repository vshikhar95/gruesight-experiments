"""The claim tags of a pre-registration (gates section 4, 5; stdlib only).
In the D (Data strategy) and A (Answer strategy) sections, every bullet and every table row (except a table's header and separator rows) carries
a claim tag: `{C:<id>}`, or `{C:manual: <who> <when>: <reason>}` for something code cannot check. A section is a heading whose title starts with
`D,` / `D.` / `D:` or `A,` / `A.` / `A:`; it runs to the next heading of the same or a higher level. Any other non-blank line in a section
(prose, a code fence) is a problem: a claim that is not a bullet or a row is a claim no tool can see. Both sections must exist."""
import re

TAG = re.compile(r"\{C:([^{}]*)\}")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*$")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
SCOPE = re.compile(r"^[^\w]*([DA])\s*[,.:]")
BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
SEPARATOR = re.compile(r"^\|?[\s:|-]*-[\s:|-]*\|?$")
MANUAL = re.compile(r"[^:,]+,[^:]+:\s*\S")   # `<who>, <when>: <reason>`, gates section 5


def parse(text):
    """(ids, manual, problems): the claim ids in the D and A items (a sorted list), the manual tags' texts, and one string per problem."""
    ids, manual, problems, seen = set(), [], [], set()
    items = []   # (section, text) of each bullet or table row
    section, level, table, cur = None, 0, 0, None
    lines = text.splitlines()
    for n, line in enumerate(lines):
        h = HEADING.match(line)
        if h:
            if section and len(h.group(1)) <= level:
                section = None
            s = SCOPE.match(h.group(2))
            if s and not section:
                section, level = s.group(1), len(h.group(1))
                seen.add(section)
            table, cur = 0, None
            continue
        if not section:
            continue
        if not line.strip():
            table, cur = 0, None
        elif line.lstrip().startswith("|"):
            cur = None
            table += 1
            # a table's header row is exempt only when a separator row follows it; the separator is exempt after such a header
            nxt = lines[n + 1].strip() if n + 1 < len(lines) else ""
            if not ((table == 1 and SEPARATOR.match(nxt)) or (table == 2 and SEPARATOR.match(line.strip()))):
                items.append([section, line.strip()])
        elif BULLET.match(line):
            table = 0
            cur = [section, line.strip()]
            items.append(cur)
        elif cur is not None and line[:1].isspace():
            cur[1] += " " + line.strip()
        else:
            table, cur = 0, None
            problems.append("section %s: a line that is neither a bullet nor a table row: %r" % (section, line.strip()[:60]))
    for s in "DA":
        if s not in seen:
            problems.append("the prereg has no %s section (a heading starting `%s,`)" % (s, s))
    for section, t in items:
        tags = TAG.findall(t)
        if not tags:
            problems.append("section %s: untagged item: %r" % (section, t[:60]))
        for body in tags:
            body = body.strip()
            if body.startswith("manual:"):
                if not MANUAL.match(body[7:].strip()):
                    problems.append("section %s: a manual tag must read `manual: <who>, <when>: <reason>`: %r" % (section, t[:60]))
                else:
                    manual.append(body[7:].strip())
            elif ID.match(body):
                ids.add(body)
            else:
                problems.append("section %s: %r is not a claim id" % (section, body))
    return sorted(ids), sorted(manual), problems
