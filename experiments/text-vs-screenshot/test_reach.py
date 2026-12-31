import reach as r


def card(things, x=0, depth=2):
    return {"x": x, "y": 0, "hp": 40, "depth": depth, "known": ["." * 40], "things": [{"kind": k, "name": n, "x": tx, "y": 0, "visible": v} for k, n, tx, v in things]}


def test_target_in_plain_view_and_far_enough():
    assert r.target_in(card([("item", "a scroll", 10, True)]), "item") == {"kind": "item", "name": "scroll", "x": 10, "y": 0, "steps": 10}
    assert not r.target_in(card([("item", "a scroll", 10, False)]), "item")  # remembered, not in view
    assert not r.target_in(card([("item", "a scroll", 5, True)]), "item")
    assert not r.target_in(card([("item", "a scroll", 10, True), ("item", "a scroll", 12, True)]), "item")
    assert not r.target_in(card([("up", "the dungeon exit", 10, True)], depth=1), "up")


def play(monkeypatch, kind, cards):
    class Fake:
        def __init__(self, *_): self.n = 0
        def call(self, **_): self.n += 1; return {"tick": self.n}
        def card(self): x, d = cards[self.n - 1]; return card([], x, d)
        def close(self): pass
    monkeypatch.setattr(r.c, "Game", Fake)
    start = {"seed": 1, "keys": [], "x": 0, "y": 0, "depth": 2, "target": {"kind": kind, "x": 9, "y": 0}}
    return r.reached(".", start, [{"buttons": [], "frames": 1}, {"buttons": ["right"], "frames": len(cards) - 1}])


def test_reached(monkeypatch):
    assert play(monkeypatch, "item", [(0, 2), (8, 2), (9, 2), (10, 2)])["keys_used"] == 2
    assert not play(monkeypatch, "item", [(0, 2), (8, 2)])["reached"]
    assert play(monkeypatch, "down", [(0, 2), (8, 2), (3, 3)])["reached"]
    assert not play(monkeypatch, "down", [(0, 2), (4, 2), (4, 3)])["reached"]  # fell into a chasm
