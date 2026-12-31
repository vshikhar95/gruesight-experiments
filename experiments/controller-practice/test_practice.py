import copy
import tomllib
import unittest

from practice import HERE, splits
from crossing import FETCH, RETURN, controls, propose

SCREEN = """Collect the lantern and bring it back to the beacon.
Position 5 (on ground) | Water 6..7 | Falls 0
Lantern: 12 right | Beacon: unlit, 4 left"""


class PracticeTests(unittest.TestCase):
    def test_split_rejects_sibling_or_duplicate_checkpoint(self):
        plan = tomllib.loads((HERE / "plan.toml").read_text())
        for change in ({"family": "water-6"}, {"seed": 0}):
            bad = copy.deepcopy(plan)
            bad["test"][0].update(change)
            with self.assertRaises(ValueError):
                splits(bad)

    def test_waypoint_and_practice_change_independent_decisions(self):
        row = {"run": "practice", "tick": 5, "observation": SCREEN, "goal": FETCH, "outcome": ["fall"]}
        candidate = propose({"examples": [row]})
        self.assertEqual(candidate["evidence"], [{"run": "practice", "tick": 5}])
        lead = candidate["parameters"]["jump_lead"]
        self.assertEqual(controls(SCREEN, 0, FETCH), ["right"])
        self.assertEqual(controls(SCREEN, lead, FETCH), ["right", "jump"])
        self.assertEqual(controls(SCREEN, lead, RETURN), ["left"])


if __name__ == "__main__":
    unittest.main()
