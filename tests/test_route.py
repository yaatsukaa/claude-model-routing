import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "route.py"
EXAMPLE = ROOT / "examples" / "survey-2026-12-01.json"

spec = importlib.util.spec_from_file_location("route", SCRIPT)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)


def load_example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def load_config():
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


class ChainingTest(unittest.TestCase):

    def test_shifts_each_table_onto_the_previous_one_through_the_shared_model(self):
        sources = [
            {"values": {"sonnet": 52.1, "opus": 54.4}},
            {"values": {"haiku": 46.4, "sonnet": 52.1}},
            {"values": {"fable": 49.1, "opus": 45.5}},
        ]

        values = route.chained_values(sources)

        self.assertEqual({"sonnet", "opus", "haiku", "fable"}, set(values))
        self.assertAlmostEqual(46.4, values["haiku"])
        self.assertAlmostEqual(58.0, values["fable"])

    def test_converts_elo_ratings_into_win_rates_against_the_leader(self):
        rates = route.win_rates({"opus": 1900, "sonnet": 1800})

        self.assertAlmostEqual(50.0, rates["opus"])
        self.assertAlmostEqual(36.0, rates["sonnet"], places=1)


class DecisionTest(unittest.TestCase):

    def setUp(self):
        self.prices = {
            "haiku": {"price_in": 0.1, "price_out": 0.5},
            "sonnet": {"price_in": 2, "price_out": 10},
            "opus": {"price_in": 4, "price_out": 20},
            "fable": {"price_in": 8, "price_out": 40},
        }
        self.config = {"aliases": ["haiku", "sonnet", "opus", "fable"], "tolerance_points": 3, "min_coverage": 0.5}

    def test_picks_the_cheapest_model_within_the_tolerance(self):
        tables = {"bench": {"haiku": 40, "sonnet": 63.9, "opus": 65.8, "fable": 65.8}}

        decision = route.decide({"bench": 1.0}, tables, self.prices, self.config)

        self.assertEqual("sonnet", decision["model"])

    def test_keeps_the_best_model_when_the_others_are_beyond_the_tolerance(self):
        tables = {"bench": {"sonnet": 60, "opus": 66, "fable": 70}}

        decision = route.decide({"bench": 1.0}, tables, self.prices, self.config)

        self.assertEqual("fable", decision["model"])
        self.assertIn("not enough data: haiku", decision["reason"])

    def test_widening_the_tolerance_moves_the_category_to_a_cheaper_model(self):
        tables = {"bench": {"sonnet": 60, "opus": 66, "fable": 70}}

        decision = route.decide({"bench": 1.0}, tables, self.prices, {**self.config, "tolerance_points": 5})

        self.assertEqual("opus", decision["model"])

    def test_reports_insufficient_data_when_no_model_covers_half_of_the_weight(self):
        tables = {"rare": {"opus": 70, "fable": 72}}

        decision = route.decide({"rare": 0.2, "missing": 0.8}, tables, self.prices, self.config)

        self.assertIsNone(decision["model"])
        self.assertEqual("insufficient data", decision["reason"])

    def test_example_survey_gives_the_documented_table(self):
        routing = route.compute_routing(load_example(), load_config())

        models = {name: decision["model"] for name, decision in routing["categories"].items()}
        self.assertEqual({"coding": "opus", "review": "opus", "planning": "opus", "exploration": "opus",
                          "tooling": "sonnet", "browser": "opus", "web-research": "sonnet", "writing": "sonnet"},
                         models)


class ValidationTest(unittest.TestCase):

    def setUp(self):
        self.config = load_config()
        self.survey = load_example()

    def test_accepts_the_example_survey(self):
        route.validate(self.survey, self.config)

    def test_rejects_a_source_that_shares_no_model_with_the_previous_ones(self):
        survey = copy.deepcopy(self.survey)
        survey["scores"]["osworld"]["sources"] = [
            {"source": "https://example.com/a", "label": "a", "values": {"haiku": 70, "sonnet": 80}},
            {"source": "https://example.com/b", "label": "b", "values": {"opus": 85, "fable": 88}},
        ]

        with self.assertRaisesRegex(route.InvalidSurvey, "no alias in common"):
            route.validate(survey, self.config)

    def test_rejects_a_percentage_out_of_range(self):
        survey = copy.deepcopy(self.survey)
        survey["scores"]["terminal-bench"]["sources"][0]["values"]["opus"] = 140

        with self.assertRaisesRegex(route.InvalidSurvey, "not a percentage"):
            route.validate(survey, self.config)

    def test_rejects_an_unknown_benchmark(self):
        survey = copy.deepcopy(self.survey)
        survey["scores"]["unknown-bench"] = {"unit": "%", "sources": []}

        with self.assertRaisesRegex(route.InvalidSurvey, "unknown benchmark"):
            route.validate(survey, self.config)


class CommandLineTest(unittest.TestCase):

    def setUp(self):
        self.cache = tempfile.TemporaryDirectory()
        self.environment = {**os.environ, route.CACHE_DIR_VARIABLE: self.cache.name}

    def tearDown(self):
        self.cache.cleanup()

    def run_route(self, *arguments, stdin=None):
        return subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *arguments], input=stdin, text=True,
                              capture_output=True, env=self.environment)

    def test_status_asks_for_a_survey_until_one_is_ingested(self):
        self.assertEqual(route.EXIT_STALE, self.run_route("status").returncode)

        ingest = self.run_route("ingest", "--tokens", "1000", stdin=EXAMPLE.read_text(encoding="utf-8"))

        self.assertEqual(route.EXIT_OK, ingest.returncode, ingest.stderr)
        self.assertIn("Changes: first table", ingest.stdout)
        status = self.run_route("status")
        self.assertEqual(route.EXIT_OK, status.returncode)
        self.assertIn("1,000 tokens", status.stdout)

    def test_rejected_survey_returns_code_2_and_stores_nothing(self):
        result = self.run_route("ingest", stdin="{\"aliases\": {}}")

        self.assertEqual(route.EXIT_INVALID, result.returncode)
        self.assertEqual([], list(Path(self.cache.name).glob("survey-*.json")))

    def test_off_disables_status_and_claim_until_on(self):
        self.run_route("off")

        self.assertEqual(route.EXIT_DISABLED, self.run_route("status").returncode)
        self.assertEqual(route.EXIT_DISABLED, self.run_route("claim").returncode)

        self.run_route("on")
        self.assertEqual(route.EXIT_STALE, self.run_route("status").returncode)

    def test_a_second_claim_the_same_day_is_refused(self):
        self.assertEqual(route.EXIT_OK, self.run_route("claim").returncode)

        self.assertEqual(route.EXIT_CLAIMED, self.run_route("claim").returncode)
        self.assertEqual(route.EXIT_CLAIMED, self.run_route("status").returncode)

    def test_simulate_prints_one_column_per_tolerance(self):
        self.run_route("ingest", stdin=EXAMPLE.read_text(encoding="utf-8"))

        result = self.run_route("simulate", "2", "5")

        self.assertEqual(route.EXIT_OK, result.returncode)
        self.assertIn("| browser | fable | sonnet |", result.stdout)


if __name__ == "__main__":
    unittest.main()
