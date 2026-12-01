import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "model-routing"
SCRIPT = SKILL_DIR / "route.py"
EXAMPLE = SKILL_DIR / "examples" / "survey-2026-12-01.json"

spec = importlib.util.spec_from_file_location("route", SCRIPT)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)


def load_example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def load_defaults():
    return json.loads((SKILL_DIR / "config.json").read_text(encoding="utf-8"))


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
        self.config = {"aliases": ["haiku", "sonnet", "opus", "fable"], "min_coverage": 0.5}

    def test_picks_the_cheapest_model_within_the_tolerance(self):
        tables = {"bench": {"haiku": 40, "sonnet": 63.9, "opus": 65.8, "fable": 65.8}}

        decision = route.decide({"bench": 1.0}, tables, self.prices, self.config, 3)

        self.assertEqual("sonnet", decision["model"])

    def test_keeps_the_best_model_when_the_others_are_beyond_the_tolerance(self):
        tables = {"bench": {"sonnet": 60, "opus": 66, "fable": 70}}

        decision = route.decide({"bench": 1.0}, tables, self.prices, self.config, 3)

        self.assertEqual("fable", decision["model"])
        self.assertIn("not enough data: haiku", decision["reason"])

    def test_widening_the_tolerance_moves_the_category_to_a_cheaper_model(self):
        tables = {"bench": {"sonnet": 60, "opus": 66, "fable": 70}}

        decision = route.decide({"bench": 1.0}, tables, self.prices, self.config, 5)

        self.assertEqual("opus", decision["model"])

    def test_reports_insufficient_data_when_no_model_covers_half_of_the_weight(self):
        tables = {"rare": {"opus": 70, "fable": 72}}

        decision = route.decide({"rare": 0.2, "missing": 0.8}, tables, self.prices, self.config, 3)

        self.assertIsNone(decision["model"])
        self.assertEqual("insufficient data", decision["reason"])

    def test_example_survey_gives_the_documented_table(self):
        routing = route.compute_routing(load_example(), load_defaults())

        models = {name: decision["model"] for name, decision in routing["categories"].items()}
        self.assertEqual({"coding": "opus", "review": "opus", "planning": "opus", "exploration": "opus",
                          "tooling": "sonnet", "browser": "opus", "web-research": "sonnet", "writing": "sonnet"},
                         models)


    def test_a_category_with_its_own_tolerance_does_not_use_the_general_one(self):
        config = {**load_defaults(), "tolerance_points_by_category": {"review": 1}}

        categories = route.compute_routing(load_example(), config)["categories"]

        self.assertEqual(("fable", 1), (categories["review"]["model"], categories["review"]["tolerance"]))
        self.assertEqual(("opus", 3), (categories["coding"]["model"], categories["coding"]["tolerance"]))


class SurveyValidationTest(unittest.TestCase):

    def setUp(self):
        self.config = load_defaults()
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

    def test_rejects_a_survey_that_leaves_out_a_configured_benchmark(self):
        survey = copy.deepcopy(self.survey)
        del survey["scores"]["osworld"]

        with self.assertRaisesRegex(route.InvalidSurvey, "benchmarks missing from `scores`: osworld"):
            route.validate(survey, self.config)


class SettingsValidationTest(unittest.TestCase):

    def test_accepts_the_shipped_defaults(self):
        route.validate_config(load_defaults())

    def test_rejects_a_weight_on_a_benchmark_that_is_not_listed(self):
        config = load_defaults()
        config["categories"]["coding"]["benchmarks"]["terminal-bench-4"] = 0.4

        with self.assertRaisesRegex(route.InvalidSettings, "category coding: unknown benchmark terminal-bench-4"):
            route.validate_config(config)

    def test_rejects_a_refresh_interval_below_one_day(self):
        for interval in (0, 2.5, True, "7"):
            with self.subTest(interval=interval), self.assertRaisesRegex(route.InvalidSettings,
                                                                         "refresh_interval_days"):
                route.validate_config({**load_defaults(), "refresh_interval_days": interval})


    def test_rejects_a_negative_tolerance_for_a_category(self):
        with self.assertRaisesRegex(route.InvalidSettings, "tolerance_points_by_category"):
            route.validate_config({**load_defaults(), "tolerance_points_by_category": {"review": -1}})

    def test_category_tolerances_add_up_across_files_and_null_removes_one(self):
        config = {"tolerance_points_by_category": {}}

        route.merge_settings(config, {"tolerance_points_by_category": {"review": 1, "tooling": 6}})
        route.merge_settings(config, {"tolerance_points_by_category": {"review": None, "coding": 2}})

        self.assertEqual({"tooling": 6, "coding": 2}, config["tolerance_points_by_category"])


class SandboxedCase(unittest.TestCase):

    def setUp(self):
        self.sandbox = tempfile.TemporaryDirectory()
        root = Path(self.sandbox.name)
        self.home = root / "home"
        self.project = root / "project"
        self.cache = root / "cache"
        for directory in (self.home / ".claude", self.project / ".claude", self.cache):
            directory.mkdir(parents=True)
        self.environment = {key: value for key, value in os.environ.items()
                            if key not in (route.PROJECT_CONFIG_VARIABLE, route.PROJECT_DIR_VARIABLE)}
        self.environment.update({"HOME": str(self.home), route.CACHE_DIR_VARIABLE: str(self.cache)})

    def tearDown(self):
        self.sandbox.cleanup()

    def run_route(self, *arguments, stdin=None, environment=None, cwd=None):
        return subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *arguments], input=stdin, text=True,
                              capture_output=True, cwd=cwd or self.project,
                              env={**self.environment, **(environment or {})})

    def git(self, *arguments, cwd=None):
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *arguments],
                       cwd=cwd or self.project, env=self.environment, check=True, capture_output=True)

    def read_settings(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def store_survey(self, age_in_days, survey=None):
        day = date.today() - timedelta(days=age_in_days)
        content = survey or load_example()
        (self.cache / f"survey-{day.isoformat()}.json").write_text(json.dumps(content), encoding="utf-8")

    def write_settings(self, path, settings):
        path.write_text(json.dumps(settings), encoding="utf-8")


class CommandLineTest(SandboxedCase):

    def test_status_asks_for_a_survey_until_one_is_ingested(self):
        self.assertEqual(route.EXIT_STALE, self.run_route("status").returncode)

        ingest = self.run_route("ingest", "--tokens", "1000", stdin=EXAMPLE.read_text(encoding="utf-8"))

        self.assertEqual(route.EXIT_OK, ingest.returncode, ingest.stderr)
        self.assertIn("Changes: first table", ingest.stdout)
        status = self.run_route("status")
        self.assertEqual(route.EXIT_OK, status.returncode)
        self.assertIn("1,000 tokens", status.stdout)

    def test_a_survey_stays_valid_for_the_refresh_interval(self):
        self.store_survey(age_in_days=6)

        status = self.run_route("status")

        self.assertEqual(route.EXIT_OK, status.returncode)
        self.assertIn("Table up to date; next survey from "
                      f"{(date.today() + timedelta(days=1)).isoformat()}", status.stdout)

    def test_a_survey_is_due_once_the_refresh_interval_has_passed(self):
        self.store_survey(age_in_days=7)

        status = self.run_route("status")

        self.assertEqual(route.EXIT_STALE, status.returncode)
        self.assertIn("Survey due: the latest survey is 7 days old, refresh every 7 days.", status.stdout)
        self.assertIn("coding -> opus", status.stdout)

    def test_the_refresh_interval_comes_from_the_settings(self):
        self.store_survey(age_in_days=1)
        self.write_settings(self.home / ".claude" / "model-routing.json", {"refresh_interval_days": 1})

        status = self.run_route("status")

        self.assertEqual(route.EXIT_STALE, status.returncode)
        self.assertIn("refresh every 1 day.", status.stdout)

    def test_a_benchmark_added_to_the_settings_makes_the_survey_due(self):
        survey = load_example()
        del survey["scores"]["osworld"]
        self.store_survey(age_in_days=0, survey=survey)

        status = self.run_route("status")

        self.assertEqual(route.EXIT_STALE, status.returncode)
        self.assertIn("Survey due: benchmarks not collected yet: osworld.", status.stdout)

    def test_project_settings_override_personal_settings_key_by_key(self):
        self.store_survey(age_in_days=0)
        self.write_settings(self.home / ".claude" / "model-routing.json",
                            {"tolerance_points": 2, "refresh_interval_days": 30})
        self.write_settings(self.project / ".claude" / "model-routing.json", {"tolerance_points": 5})

        status = self.run_route("status")

        self.assertEqual(route.EXIT_OK, status.returncode, status.stderr)
        self.assertIn("tolerance 5 pts", status.stdout)
        self.assertIn(f"next survey from {(date.today() + timedelta(days=30)).isoformat()}", status.stdout)
        self.assertIn("Settings overridden by:", status.stdout)

    def test_the_named_settings_file_replaces_the_project_file(self):
        self.store_survey(age_in_days=0)
        self.write_settings(self.project / ".claude" / "model-routing.json", {"tolerance_points": 5})
        named = Path(self.sandbox.name) / "team.json"
        self.write_settings(named, {"categories": {
            "revue": {"description": "relire et juger", "benchmarks": {"frontiercode": 1.0}}}})

        status = self.run_route("status", environment={route.PROJECT_CONFIG_VARIABLE: str(named)})

        self.assertEqual(route.EXIT_OK, status.returncode, status.stderr)
        self.assertIn("tolerance 3 pts", status.stdout)
        self.assertIn("- revue -> ", status.stdout)
        self.assertNotIn("coding", status.stdout)

    def test_invalid_settings_return_code_6_with_the_reason(self):
        self.write_settings(self.project / ".claude" / "model-routing.json", {"refresh_interval_days": 0})

        status = self.run_route("status")

        self.assertEqual(route.EXIT_SETTINGS, status.returncode)
        self.assertIn("Invalid settings: `refresh_interval_days` must be a whole number of days", status.stderr)

    def test_rejected_survey_returns_code_2_and_stores_nothing(self):
        result = self.run_route("ingest", stdin="{\"aliases\": {}}")

        self.assertEqual(route.EXIT_REFUSED, result.returncode)
        self.assertEqual([], list(self.cache.glob("survey-*.json")))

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
        self.store_survey(age_in_days=0)

        result = self.run_route("simulate", "2", "5")

        self.assertEqual(route.EXIT_OK, result.returncode)
        self.assertIn("| Category | 2 pts | 5 pts | Now |", result.stdout)
        self.assertIn("| browser | fable | sonnet | opus (3 pts) |", result.stdout)

    def test_status_shows_the_categories_that_have_their_own_tolerance(self):
        self.store_survey(age_in_days=0)
        self.write_settings(self.project / ".claude" / "model-routing.json",
                            {"tolerance_points_by_category": {"review": 1}})

        status = self.run_route("status")

        self.assertEqual(route.EXIT_OK, status.returncode, status.stderr)
        self.assertIn("tolerance 3 pts (review 1)", status.stdout)
        self.assertIn("- review -> fable", status.stdout)
        self.assertIn("- coding -> opus", status.stdout)

    def test_a_tolerance_for_a_category_of_another_project_is_ignored_and_reported(self):
        self.store_survey(age_in_days=0)
        self.write_settings(self.home / ".claude" / "model-routing.json",
                            {"tolerance_points_by_category": {"revue": 1}})

        status = self.run_route("status")

        self.assertEqual(route.EXIT_OK, status.returncode, status.stderr)
        self.assertIn("Tolerances ignored, no such category here: revue", status.stdout)
        self.assertIn("- review -> opus", status.stdout)

    def test_the_local_file_next_to_the_project_file_wins_over_it(self):
        self.store_survey(age_in_days=0)
        self.write_settings(self.project / ".claude" / "model-routing.json", {"tolerance_points": 5})
        self.write_settings(self.project / ".claude" / "model-routing.local.json", {"tolerance_points": 2})

        status = self.run_route("status")

        self.assertEqual(route.EXIT_OK, status.returncode, status.stderr)
        self.assertIn("tolerance 2 pts", status.stdout)


class ToleranceCommandTest(SandboxedCase):

    def setUp(self):
        super().setUp()
        self.user_file = self.home / ".claude" / "model-routing.json"
        self.project_file = self.project / ".claude" / "model-routing.json"
        self.local_file = self.project / ".claude" / "model-routing.local.json"

    def test_shows_the_tolerances_in_force_and_where_to_change_them(self):
        result = self.run_route("tolerance")

        self.assertEqual(route.EXIT_OK, result.returncode, result.stderr)
        self.assertIn("General tolerance: 3 pts", result.stdout)
        self.assertIn("No category has a tolerance of its own.", result.stdout)
        self.assertIn("model-routing.json (not created yet)", result.stdout)

    def test_without_a_project_file_the_general_tolerance_goes_to_the_personal_file(self):
        self.store_survey(age_in_days=0)

        result = self.run_route("tolerance", "5")

        self.assertEqual(route.EXIT_OK, result.returncode, result.stderr)
        self.assertEqual({"tolerance_points": 5}, self.read_settings(self.user_file))
        self.assertIn("General tolerance: 5 pts", result.stdout)
        self.assertIn("- browser -> sonnet", result.stdout)

    def test_with_a_project_file_a_category_tolerance_goes_to_the_local_file(self):
        self.write_settings(self.project_file, {"tolerance_points": 4})

        result = self.run_route("tolerance", "review", "1.5")

        self.assertEqual(route.EXIT_OK, result.returncode, result.stderr)
        self.assertEqual({"tolerance_points_by_category": {"review": 1.5}}, self.read_settings(self.local_file))
        self.assertFalse(self.user_file.exists())
        self.assertIn("General tolerance: 4 pts", result.stdout)
        self.assertIn("Own tolerance: review 1.5 pts", result.stdout)

    def test_default_drops_a_personal_tolerance(self):
        self.write_settings(self.project_file, {})
        self.run_route("tolerance", "3.5")
        self.run_route("tolerance", "tooling", "6")

        self.run_route("tolerance", "tooling", "default")
        result = self.run_route("tolerance", "default")

        self.assertEqual({}, self.read_settings(self.local_file))
        self.assertIn("General tolerance: 3 pts", result.stdout)
        self.assertIn("No category has a tolerance of its own.", result.stdout)

    def test_default_masks_a_tolerance_the_project_gives_a_category(self):
        self.write_settings(self.project_file, {"tolerance_points_by_category": {"review": 1}})

        result = self.run_route("tolerance", "review", "default")

        self.assertEqual({"tolerance_points_by_category": {"review": None}}, self.read_settings(self.local_file))
        self.assertIn("No category has a tolerance of its own.", result.stdout)

    def test_refuses_a_category_that_does_not_exist(self):
        result = self.run_route("tolerance", "revue", "2")

        self.assertEqual(route.EXIT_REFUSED, result.returncode)
        self.assertIn("No such category: revue. Categories: coding, review", result.stderr)
        self.assertFalse(self.user_file.exists())

    def test_refuses_a_value_that_is_not_a_number_of_points(self):
        for values in (["review"], ["review", "low"], ["-1"], ["review", "2", "3"]):
            with self.subTest(values=values):
                result = self.run_route("tolerance", *values)

                self.assertEqual(route.EXIT_REFUSED, result.returncode)
                self.assertIn("Usage: tolerance", result.stderr)

    def test_says_when_git_does_not_ignore_the_local_file(self):
        self.write_settings(self.project_file, {})
        self.git("init", "-q")

        tracked = self.run_route("tolerance", "5")
        (self.project / ".gitignore").write_text(".claude/model-routing.local.json\n", encoding="utf-8")
        ignored = self.run_route("tolerance", "4")

        self.assertIn("model-routing.local.json is not ignored by git here", tracked.stdout)
        self.assertNotIn("is not ignored by git", ignored.stdout)


class WorktreeTest(SandboxedCase):

    def setUp(self):
        super().setUp()
        self.linked = Path(self.sandbox.name) / "linked"
        self.write_settings(self.project / ".claude" / "model-routing.json", {})
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "settings")
        self.git("worktree", "add", "-q", "-b", "linked", str(self.linked))
        self.main_local = self.project / ".claude" / "model-routing.local.json"

    def test_a_linked_worktree_reads_the_local_file_of_the_main_worktree(self):
        self.store_survey(age_in_days=0)
        self.write_settings(self.main_local, {"tolerance_points": 6})

        status = self.run_route("status", cwd=self.linked)

        self.assertEqual(route.EXIT_OK, status.returncode, status.stderr)
        self.assertIn("tolerance 6 pts", status.stdout)

    def test_a_tolerance_set_from_a_linked_worktree_goes_to_the_main_worktree(self):
        result = self.run_route("tolerance", "review", "2", cwd=self.linked)

        self.assertEqual(route.EXIT_OK, result.returncode, result.stderr)
        self.assertEqual({"tolerance_points_by_category": {"review": 2}}, self.read_settings(self.main_local))
        self.assertFalse((self.linked / ".claude" / "model-routing.local.json").exists())


class GuardTest(SandboxedCase):

    def guard(self, tool_input, tool_name="Agent"):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool_name, "tool_input": tool_input}
        return self.run_route("guard", stdin=json.dumps(event))

    def test_refuses_a_subagent_without_a_model_when_the_table_is_complete(self):
        self.store_survey(age_in_days=0)

        result = self.guard({"subagent_type": "general-purpose", "prompt": "list the files"})

        self.assertEqual(route.EXIT_REFUSED, result.returncode)
        self.assertIn("launched without a `model`", result.stderr)
        self.assertIn(f"{SCRIPT} status", result.stderr)

    def test_lets_a_subagent_with_a_model_through(self):
        self.store_survey(age_in_days=0)

        result = self.guard({"subagent_type": "general-purpose", "prompt": "list the files", "model": "sonnet"})

        self.assertEqual(route.EXIT_OK, result.returncode)

    def test_lets_a_fork_through(self):
        self.store_survey(age_in_days=0)

        self.assertEqual(route.EXIT_OK, self.guard({"subagent_type": "fork", "prompt": "go on"}).returncode)

    def test_lets_everything_through_without_a_table(self):
        self.assertEqual(route.EXIT_OK, self.guard({"subagent_type": "Explore", "prompt": "find it"}).returncode)

    def test_lets_everything_through_when_routing_is_off(self):
        self.store_survey(age_in_days=0)
        self.run_route("off")

        self.assertEqual(route.EXIT_OK, self.guard({"subagent_type": "Explore", "prompt": "find it"}).returncode)

    def test_lets_everything_through_when_the_check_is_turned_off(self):
        self.store_survey(age_in_days=0)
        self.write_settings(self.home / ".claude" / "model-routing.json", {"require_model": False})

        self.assertEqual(route.EXIT_OK, self.guard({"subagent_type": "Explore", "prompt": "find it"}).returncode)

    def test_lets_everything_through_when_a_category_has_no_model(self):
        survey = load_example()
        survey["scores"]["osworld"]["sources"] = []
        self.store_survey(age_in_days=0, survey=survey)

        self.assertEqual(route.EXIT_OK, self.guard({"subagent_type": "Explore", "prompt": "find it"}).returncode)

    def test_ignores_the_other_tools_a_loose_matcher_would_send(self):
        self.store_survey(age_in_days=0)

        for tool_name in ("TaskCreate", "ListAgents", "Bash"):
            with self.subTest(tool_name=tool_name):
                self.assertEqual(route.EXIT_OK, self.guard({"subject": "x"}, tool_name=tool_name).returncode)

    def test_ignores_an_event_it_cannot_read(self):
        self.store_survey(age_in_days=0)

        self.assertEqual(route.EXIT_OK, self.run_route("guard", stdin="not json").returncode)


class PluginManifestTest(unittest.TestCase):

    def test_the_script_the_plugin_and_the_marketplace_carry_the_same_version(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        entry = next(entry for entry in marketplace["plugins"] if entry["name"] == plugin["name"])

        self.assertEqual(route.VERSION, plugin["version"])
        self.assertEqual(route.VERSION, entry["version"])

    def test_the_hook_calls_the_guard_of_the_shipped_script(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        command = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]

        self.assertIn("${CLAUDE_PLUGIN_ROOT}/skills/model-routing/route.py", command)
        self.assertTrue(command.endswith(" guard"))
        self.assertTrue((ROOT / "skills" / "model-routing" / "route.py").is_file())


if __name__ == "__main__":
    unittest.main()
