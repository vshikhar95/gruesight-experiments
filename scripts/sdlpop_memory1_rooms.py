#!/usr/bin/env python3
"""Room sequence per run of a study ledger (read-only). usage: sdlpop_memory1_rooms.py <ledger.jsonl> [--expect N]
Rooms come from the run's trace.jsonl room_enter events; prints one line per run and a summary."""
import collections, json, sys
ledger = sys.argv[1]
rows = [json.loads(l) for l in open(ledger)]
expect = int(sys.argv[sys.argv.index('--expect') + 1]) if '--expect' in sys.argv else None
assert rows and (expect is None or len(rows) == expect), (len(rows), expect)
out = []
for r in rows:
    ev = [json.loads(l) for l in open(r['run'] + '/trace.jsonl')]
    rooms = [(e['tick'], e['data']['room']) for e in ev if e.get('kind') == 'room_enter']
    assert rooms, r['run']
    out.append(dict(run=r['run'].rsplit('/', 1)[1], arm=r['arm'], role=r['role'], parent=r['parent_tick'], notes=r['notes_before'], acts=r['acts'], rooms=rooms))
if '--json' in sys.argv: print(json.dumps(out))
else:
    for o in out: print(o['run'][-30:], o['arm'], o['role'], 'ck%d' % o['parent'], 'n%d' % o['notes'], 'acts%d' % o['acts'], ' '.join('%d@%d' % (r, t) for t, r in o['rooms']))
    c = collections.Counter((o['parent'], tuple(sorted({r for _, r in o['rooms']}))) for o in out)
    print('N=%d' % len(out)); [print(k, v) for k, v in sorted(c.items())]
