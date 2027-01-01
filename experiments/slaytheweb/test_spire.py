import spire


def event(tick, kind, **data):
    return {"type": "event", "tick": tick, "kind": kind, "data": data}


def test_outcome():
    won = [event(1, "floor", floor=1), event(120, "floor", floor=11), event(130, "won")]
    assert spire.outcome(won) == {"end": "reached", "reached": True, "keys": 130, "level": 11}
    assert spire.outcome([event(1, "floor", floor=1), event(40, "death")])["end"] == "died"
    assert spire.outcome([event(600, "floor", floor=2)])["end"] == "out of keys"
    assert spire.outcome(won, limit=100)["end"] == "out of keys"
