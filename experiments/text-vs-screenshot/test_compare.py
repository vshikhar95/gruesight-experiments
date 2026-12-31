import compare as c

CARD = {"x": 1, "y": 1, "hp": 20, "max_hp": 40, "open": {d: d == "right" for d in c.DIRS},
        "known": ["#######", "#...x.#", "###..##", "#######"],
        "things": [{"kind": "enemy", "name": "rat", "x": 4, "y": 2, "visible": True}]}


def test_routes_go_round_corners_and_danger():
    # right, right, then diagonally past nothing solid; the first step is always right
    assert c.first_steps(CARD, 4, 2) == (3, {"right"})
    assert c.first_steps(CARD, 4, 1) == (None, set())  # dangerous square
    assert c.first_steps(CARD, 1, 1) == (None, set())


def test_diagonal_past_a_wall_corner_is_not_a_step():
    assert "downright" not in {d for _, _, d in c.steps_from(CARD, 2, 1)}


def test_scoring():
    import random
    t = c.truth(CARD, random.Random(0))
    assert t["enemy"] == ["rat"] and t["enemy_side"] == ["right/down"] and t["enemy_steps"] == 3 and t["health"] == 50
    right = {"blocked": [d for d in c.DIRS if d != "right"], "enemy": "a Rat", "enemy_side": "right/down", "enemy_steps": 4, "health": "52%", "route": "right"}
    assert set(c.score(t, right).values()) == {1}
    assert set(c.score(t, None).values()) == {0}
    assert c.score(t, right | {"health": 60, "enemy_steps": True})["health"] == 0


def test_the_last_json_object_counts():
    assert c.last_json('I think {"blocked": ["up"]} no: ```{"blocked": [], "enemy": "none"}```') == {"blocked": [], "enemy": "none"}
    assert c.last_json("no idea") is None


def test_paid_models_are_refused(tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        c.ask(tmp_path, "openrouter", "openai/gpt-6", 1, 1, 1, 0)
