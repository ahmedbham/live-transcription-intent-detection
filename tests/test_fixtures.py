import unittest
from collections import Counter
from pathlib import Path

from transcription_demo.fixtures import generate, scenarios


class FixtureTests(unittest.TestCase):
    def test_scenarios_cover_each_category_and_have_unique_ids(self):
        records = list(scenarios())
        self.assertEqual(len(records), 30)
        self.assertEqual(len({record["id"] for record in records}), 30)
        self.assertEqual(set(Counter(record["category"] for record in records).values()), {10})
        self.assertGreater(len({record["delay_seconds"] for record in records}), 1)

    def test_rejects_unsafe_scenario_ids(self):
        with self.assertRaisesRegex(ValueError, "Scenario IDs"):
            generate(Path("unused"), [{"id": "../unsafe", "delay_seconds": 1}])
