#!/usr/bin/env python3
"""Model routing table for Claude Code subagents.

A subagent collects public benchmark results and prices every `refresh_interval_days`; this script validates that
survey, chains tables that only compare some of the models, and picks for each task category the cheapest model
whose score is within the tolerance of the best: `tolerance_points`, or the category's own value in
`tolerance_points_by_category`. Surveys are cached per user, so one survey serves every project and worktree of the
machine. The table is always computed from the latest survey and the current settings: changing a setting takes
effect immediately, without a new survey. Standard library only.
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

VERSION = "0.3.0"
SKILL_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_FILE = SKILL_DIR / "config.json"
USER_CONFIG_FILE = Path.home() / ".claude" / "model-routing.json"
PROJECT_CONFIG_PATH = Path(".claude") / "model-routing.json"
PROJECT_CONFIG_VARIABLE = "MODEL_ROUTING_CONFIG"
PROJECT_DIR_VARIABLE = "CLAUDE_PROJECT_DIR"
LOCAL_SUFFIX = ".local"
GENERAL_TOLERANCE = "tolerance_points"
CATEGORY_TOLERANCES = "tolerance_points_by_category"
DEFAULT_WORD = "default"
TOLERANCE_USAGE = ("Usage: tolerance <points> | tolerance <category> <points> | tolerance <category> default | "
                   "tolerance default")
CACHE_DIR_VARIABLE = "MODEL_ROUTING_CACHE_DIR"
UNIT_PERCENT = "%"
UNIT_ELO = "elo"
ELO_SCALE = 400
EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_STALE = 3
EXIT_CLAIMED = 4
EXIT_DISABLED = 5
EXIT_SETTINGS = 6
CLAIM_VALIDITY = timedelta(hours=2)
JOURNAL_SHOWN = 7
SURVEY_PREFIX = "survey-"
JOURNAL_FILE = "journal.jsonl"
SWITCH_FILE = "switch"
SWITCH_ON = "on"
SWITCH_OFF = "off"
FORK_AGENT = "fork"
SUBAGENT_TOOLS = ("Agent", "Task")


class InvalidSurvey(Exception):
    pass


class InvalidSettings(Exception):
    pass


def project_config_file():
    explicit = os.environ.get(PROJECT_CONFIG_VARIABLE)
    if explicit:
        return Path(explicit)
    start = Path(os.environ.get(PROJECT_DIR_VARIABLE) or Path.cwd())
    for directory in (start, *start.parents):
        candidate = directory / PROJECT_CONFIG_PATH
        if candidate.is_file() and candidate.resolve() != USER_CONFIG_FILE.resolve():
            return candidate
    return None


def git_output(directory, *arguments):
    try:
        return subprocess.run(["git", *arguments], cwd=directory, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def path_in_main_worktree(path):
    directory = path.parent
    top_level = git_output(directory, "rev-parse", "--show-toplevel")
    common = git_output(directory, "rev-parse", "--git-common-dir")
    if not top_level or not common:
        return None
    common_dir = (directory / common).resolve()
    worktree_root = Path(top_level).resolve()
    if common_dir.name != ".git" or common_dir.parent == worktree_root:
        return None
    try:
        return common_dir.parent / path.resolve().relative_to(worktree_root)
    except ValueError:
        return None


def local_file_of(project_file):
    return project_file.with_name(f"{project_file.stem}{LOCAL_SUFFIX}{project_file.suffix}")


def personal_file():
    project = project_config_file()
    if project is None:
        return USER_CONFIG_FILE
    local = local_file_of(project)
    return path_in_main_worktree(local) or local


def override_files():
    project = project_config_file()
    candidates = [USER_CONFIG_FILE]
    if project is not None:
        local = local_file_of(project)
        candidates += [project, path_in_main_worktree(local), local]
    files = []
    for candidate in candidates:
        if candidate is None or not (candidate == project or candidate.is_file()):
            continue
        if candidate.resolve() not in [path.resolve() for path in files]:
            files.append(candidate)
    return files


def read_settings(path):
    try:
        with path.open(encoding="utf-8") as settings_file:
            settings = json.load(settings_file)
    except (OSError, json.JSONDecodeError) as error:
        raise InvalidSettings(f"{path}: {error}") from error
    if not isinstance(settings, dict):
        raise InvalidSettings(f"{path}: a JSON object is expected")
    return settings


def merge_settings(config, settings):
    for key, value in settings.items():
        if key == CATEGORY_TOLERANCES and isinstance(value, dict) and isinstance(config.get(key), dict):
            merged = {**config[key], **value}
            config[key] = {category: points for category, points in merged.items() if points is not None}
        else:
            config[key] = value


def load_config(ignored=None):
    config = {}
    for path in [DEFAULT_CONFIG_FILE, *override_files()]:
        if ignored is None or path.resolve() != ignored.resolve():
            merge_settings(config, read_settings(path))
    validate_config(config)
    return config


def require(condition, message):
    if not condition:
        raise InvalidSettings(message)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_whole_number(value):
    return isinstance(value, int) and not isinstance(value, bool)


def validate_config(config):
    aliases = config.get("aliases")
    require(isinstance(aliases, list) and aliases and all(isinstance(alias, str) and alias for alias in aliases),
            "`aliases` must be a non-empty list of model aliases")
    for switch in ("enabled_by_default", "require_model"):
        require(isinstance(config.get(switch), bool), f"`{switch}` must be true or false")
    require(is_number(config.get(GENERAL_TOLERANCE)) and config[GENERAL_TOLERANCE] >= 0,
            f"`{GENERAL_TOLERANCE}` must be a number, 0 or more")
    own = config.get(CATEGORY_TOLERANCES)
    require(isinstance(own, dict) and all(is_number(points) and points >= 0 for points in own.values()),
            f"`{CATEGORY_TOLERANCES}` must give a number, 0 or more, for each category it names")
    require(is_number(config.get("min_coverage")) and 0 < config["min_coverage"] <= 1,
            "`min_coverage` must be a number above 0, up to 1")
    require(is_whole_number(config.get("refresh_interval_days")) and config["refresh_interval_days"] >= 1,
            "`refresh_interval_days` must be a whole number of days, 1 or more")
    validate_benchmark_settings(config.get("benchmarks"))
    validate_category_settings(config.get("categories"), config["benchmarks"])


def validate_benchmark_settings(benchmarks):
    require(isinstance(benchmarks, dict) and benchmarks, "`benchmarks` must list at least one benchmark")
    for benchmark, entry in benchmarks.items():
        require(isinstance(entry, dict) and entry.get("unit") in (UNIT_PERCENT, UNIT_ELO),
                f"benchmark {benchmark}: `unit` must be \"{UNIT_PERCENT}\" or \"{UNIT_ELO}\"")


def validate_category_settings(categories, benchmarks):
    require(isinstance(categories, dict) and categories, "`categories` must list at least one category")
    for name, category in categories.items():
        require(isinstance(category, dict) and isinstance(category.get("description"), str),
                f"category {name}: `description` is missing")
        weights = category.get("benchmarks")
        require(isinstance(weights, dict) and weights, f"category {name}: `benchmarks` must give at least one weight")
        for benchmark, weight in weights.items():
            require(benchmark in benchmarks, f"category {name}: unknown benchmark {benchmark}")
            require(is_number(weight) and weight > 0, f"category {name}: the weight of {benchmark} must be above 0")


def cache_dir():
    override = os.environ.get(CACHE_DIR_VARIABLE)
    if override:
        directory = Path(override)
    else:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
        directory = Path(base) / "claude-model-routing"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def today():
    return date.today().isoformat()


def read_json(path):
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as json_file:
        return json.load(json_file)


def write_json(path, content):
    with path.open("w", encoding="utf-8") as json_file:
        json.dump(content, json_file, ensure_ascii=False, indent=2)
        json_file.write("\n")


def survey_file(directory, day):
    return directory / f"{SURVEY_PREFIX}{day}.json"


def survey_days(directory):
    return sorted(path.stem[len(SURVEY_PREFIX):] for path in directory.glob(f"{SURVEY_PREFIX}*.json"))


def latest_survey(directory, before=None):
    days = [day for day in survey_days(directory) if before is None or day < before]
    if not days:
        return None, None
    return days[-1], read_json(survey_file(directory, days[-1]))


def claim_file(directory):
    return directory / f"claim-{today()}.txt"


def active_claim(directory):
    claim = claim_file(directory)
    if not claim.exists():
        return None
    started = datetime.fromisoformat(claim.read_text(encoding="utf-8").strip())
    if datetime.now() - started > CLAIM_VALIDITY:
        return None
    return started


def is_enabled(directory, config):
    switch = directory / SWITCH_FILE
    if switch.exists():
        return switch.read_text(encoding="utf-8").strip() == SWITCH_ON
    return config["enabled_by_default"]


def is_url(value):
    return isinstance(value, str) and value.startswith("http")


def validate(survey, config):
    if not isinstance(survey, dict):
        raise InvalidSurvey("a JSON object is expected")
    aliases = survey.get("aliases")
    if not isinstance(aliases, dict) or not aliases:
        raise InvalidSurvey("`aliases` is missing or empty")
    for alias, info in aliases.items():
        validate_alias(alias, info, config)
    scores = survey.get("scores")
    if not isinstance(scores, dict):
        raise InvalidSurvey("`scores` is missing")
    missing = [benchmark for benchmark in config["benchmarks"] if benchmark not in scores]
    if missing:
        raise InvalidSurvey(f"benchmarks missing from `scores`: {', '.join(missing)} "
                            "(keep \"sources\": [] when nothing is published)")
    for benchmark, entry in scores.items():
        validate_benchmark(benchmark, entry, aliases, config)
    notes = survey.get("notes", [])
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        raise InvalidSurvey("`notes` must be a list of strings")


def validate_alias(alias, info, config):
    if alias not in config["aliases"]:
        raise InvalidSurvey(f"unknown alias: {alias}")
    if not isinstance(info, dict) or not isinstance(info.get("model_id"), str) or not info["model_id"]:
        raise InvalidSurvey(f"{alias}: `model_id` is missing")
    for price in ("price_in", "price_out"):
        if not is_number(info.get(price)) or info[price] <= 0:
            raise InvalidSurvey(f"{alias}: `{price}` must be a positive number")
    if not is_url(info.get("source")):
        raise InvalidSurvey(f"{alias}: `source` must be a URL")


def validate_benchmark(benchmark, entry, aliases, config):
    expected = config["benchmarks"].get(benchmark)
    if expected is None:
        raise InvalidSurvey(f"unknown benchmark: {benchmark}")
    if not isinstance(entry, dict) or entry.get("unit") != expected["unit"]:
        raise InvalidSurvey(f"{benchmark}: `unit` must be \"{expected['unit']}\"")
    sources = entry.get("sources")
    if not isinstance(sources, list):
        raise InvalidSurvey(f"{benchmark}: `sources` must be a list")
    covered = set()
    for position, table in enumerate(sources, start=1):
        validate_table(f"{benchmark}, source {position}", table, aliases, expected["unit"])
        if covered and not covered & set(table["values"]):
            raise InvalidSurvey(f"{benchmark}, source {position}: no alias in common with the previous sources")
        covered |= set(table["values"])


def validate_table(where, table, aliases, unit):
    if not isinstance(table, dict) or not is_url(table.get("source")):
        raise InvalidSurvey(f"{where}: `source` must be a URL")
    values = table.get("values")
    if not isinstance(values, dict) or len(values) < 2:
        raise InvalidSurvey(f"{where}: `values` must compare at least two aliases")
    for alias, value in values.items():
        if alias not in aliases:
            raise InvalidSurvey(f"{where}: alias {alias} is not in `aliases`")
        if not is_number(value):
            raise InvalidSurvey(f"{where}: {alias} has no numeric value")
        if unit == UNIT_PERCENT and not 0 <= value <= 100:
            raise InvalidSurvey(f"{where}: {alias} = {value} is not a percentage")
        if unit == UNIT_ELO and value <= 0:
            raise InvalidSurvey(f"{where}: {alias} = {value} is not an Elo rating")


def chained_values(sources):
    values = {}
    for table in sources:
        anchors = [alias for alias in table["values"] if alias in values]
        shift = sum(values[alias] - table["values"][alias] for alias in anchors) / len(anchors) if anchors else 0
        for alias, value in table["values"].items():
            values.setdefault(alias, value + shift)
    return values


def win_rates(elo_values):
    top = max(elo_values.values())
    return {alias: 100 / (1 + 10 ** ((top - value) / ELO_SCALE)) for alias, value in elo_values.items()}


def build_tables(survey):
    tables = {}
    for benchmark, entry in survey["scores"].items():
        values = chained_values(entry["sources"])
        if values and entry["unit"] == UNIT_ELO:
            values = win_rates(values)
        tables[benchmark] = values
    return tables


def coverage(weights, tables, aliases):
    covered = [benchmark for benchmark in weights
               if all(alias in tables.get(benchmark, {}) for alias in aliases)]
    return sum(weights[benchmark] for benchmark in covered) / sum(weights.values())


def price_key(prices, alias):
    return prices[alias]["price_out"], prices[alias]["price_in"]


def tolerance_of(config, category):
    return config[CATEGORY_TOLERANCES].get(category, config[GENERAL_TOLERANCE])


def decide(weights, tables, prices, config, tolerance):
    priced = [alias for alias in config["aliases"] if alias in prices]
    candidates = [alias for alias in priced if coverage(weights, tables, [alias]) >= config["min_coverage"]]
    while candidates and coverage(weights, tables, candidates) < config["min_coverage"]:
        candidates.remove(max(candidates, key=lambda removed: coverage(
            weights, tables, [alias for alias in candidates if alias != removed])))
    excluded = [alias for alias in priced if alias not in candidates]
    if not candidates:
        return {"model": None, "scores": {}, "benchmarks": [], "reason": "insufficient data"}
    return choose(candidates, excluded, weights, tables, prices, tolerance)


def choose(candidates, excluded, weights, tables, prices, tolerance):
    common = [benchmark for benchmark in weights
              if all(alias in tables.get(benchmark, {}) for alias in candidates)]
    total_weight = sum(weights[benchmark] for benchmark in common)
    scores = {alias: round(sum(tables[benchmark][alias] * weights[benchmark] for benchmark in common)
                           / total_weight, 1)
              for alias in candidates}
    best = max(candidates, key=lambda alias: (scores[alias], [-price for price in price_key(prices, alias)]))
    threshold = scores[best] - tolerance
    chosen = min((alias for alias in candidates if scores[alias] >= threshold),
                 key=lambda alias: price_key(prices, alias))
    reason = explain(chosen, best, scores, prices)
    if excluded:
        reason += f"; not enough data: {', '.join(excluded)}"
    return {"model": chosen, "scores": scores, "benchmarks": common, "reason": reason}


def explain(chosen, best, scores, prices):
    ranking = ", ".join(f"{alias} {scores[alias]:g}" for alias in sorted(scores, key=scores.get, reverse=True))
    if chosen == best:
        return f"best score ({ranking})"
    gap = round(scores[best] - scores[chosen], 1)
    return (f"{gap:g} pt behind {best}, output ${prices[chosen]['price_out']:g} vs "
            f"${prices[best]['price_out']:g}/MTok ({ranking})")


def compute_routing(survey, config):
    tables = build_tables(survey)
    prices = {alias: {key: info[key] for key in ("model_id", "price_in", "price_out")}
              for alias, info in survey["aliases"].items()}
    return {
        "collected": survey.get("collected"),
        "tolerance_points": config[GENERAL_TOLERANCE],
        "aliases": prices,
        "tables": {benchmark: {alias: round(value, 1) for alias, value in values.items()}
                   for benchmark, values in tables.items()},
        "categories": {name: {**decide(category["benchmarks"], tables, prices, config, tolerance_of(config, name)),
                              "tolerance": tolerance_of(config, name)}
                       for name, category in config["categories"].items()},
    }


def describe_changes(previous, routing):
    if previous is None:
        return ["first table"]
    changes = [f"{alias}: {previous['aliases'].get(alias, {}).get('model_id', '-')} -> {info['model_id']}"
               for alias, info in routing["aliases"].items()
               if previous["aliases"].get(alias, {}).get("model_id") != info["model_id"]]
    for name, decision in routing["categories"].items():
        former = previous["categories"].get(name, {}).get("model")
        if former != decision["model"]:
            changes.append(f"{name}: {former or '-'} -> {decision['model'] or '-'}")
    return changes


def days(count):
    return f"{count} day" if count == 1 else f"{count} days"


def refresh_reason(day, survey, config):
    if survey is None:
        return "no survey yet"
    missing = [benchmark for benchmark in config["benchmarks"] if benchmark not in survey["scores"]]
    if missing:
        return f"benchmarks not collected yet: {', '.join(missing)}"
    age = (date.today() - date.fromisoformat(day)).days
    if age >= config["refresh_interval_days"]:
        return f"the latest survey is {days(age)} old, refresh every {days(config['refresh_interval_days'])}"
    return None


def points(count):
    return f"{count:g} pt" if count == 1 else f"{count:g} pts"


def own_tolerances(config):
    return {category: value for category, value in config[CATEGORY_TOLERANCES].items()
            if category in config["categories"]}


def describe_tolerances(config):
    general = f"tolerance {points(config[GENERAL_TOLERANCE])}"
    own = ", ".join(f"{category} {value:g}" for category, value in own_tolerances(config).items())
    return f"{general} ({own})" if own else general


def print_unknown_tolerances(config):
    unknown = [category for category in config[CATEGORY_TOLERANCES] if category not in config["categories"]]
    if unknown:
        print(f"Tolerances ignored, no such category here: {', '.join(unknown)}")


def print_routing(routing, config, day):
    aliases = ", ".join(f"{alias} = {info['model_id']}" for alias, info in routing["aliases"].items())
    print(f"Table of {day} ({aliases}); {describe_tolerances(config)}")
    for name, category in config["categories"].items():
        decision = routing["categories"][name]
        print(f"- {name} -> {decision['model'] or '-'}: {category['description']}")
        print(f"    {decision['reason']}")


def print_overrides():
    overrides = override_files()
    if overrides:
        print("Settings overridden by: " + ", ".join(str(path) for path in overrides))


def print_journal(directory):
    journal = directory / JOURNAL_FILE
    if not journal.exists():
        return
    entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines() if line.strip()]
    recent = [f"{entry['date']} ({entry['tokens']:,} tokens)" if entry.get("tokens")
              else f"{entry['date']} (tokens not recorded)"
              for entry in entries[-JOURNAL_SHOWN:]]
    print("Recent surveys: " + ", ".join(recent))


def print_disabled():
    print("Model routing is off on this machine: no survey, no model imposed on subagents, and skills that name "
          "their category use their \"without routing\" model. Turn it back on with: route.py on")


def command_status(_arguments):
    config = load_config()
    directory = cache_dir()
    if not is_enabled(directory, config):
        print_disabled()
        return EXIT_DISABLED
    day, survey = latest_survey(directory)
    if survey is None:
        print("No routing table yet.")
    else:
        print_routing(compute_routing(survey, config), config, day)
    print_unknown_tolerances(config)
    print_overrides()
    print_journal(directory)
    reason = refresh_reason(day, survey, config)
    if reason is None:
        next_survey = date.fromisoformat(day) + timedelta(days=config["refresh_interval_days"])
        print(f"Table up to date; next survey from {next_survey.isoformat()}.")
        return EXIT_OK
    claim = active_claim(directory)
    if claim is not None:
        print(f"A survey has been in progress in another session since {claim:%H:%M}.")
        return EXIT_CLAIMED
    print(f"Survey due: {reason}.")
    return EXIT_STALE


def command_simulate(arguments):
    config = load_config()
    day, survey = latest_survey(cache_dir())
    if survey is None:
        print("No survey in the cache.", file=sys.stderr)
        return EXIT_STALE
    uniform = [compute_routing(survey, {**config, GENERAL_TOLERANCE: tolerance, CATEGORY_TOLERANCES: {}})["categories"]
               for tolerance in arguments.tolerances]
    current = compute_routing(survey, config)["categories"]
    print(f"Survey of {day}; current settings: {describe_tolerances(config)}")
    print("| Category | " + " | ".join(points(tolerance) for tolerance in arguments.tolerances) + " | Now |")
    print("|---|" + "---|" * (len(arguments.tolerances) + 1))
    for name in config["categories"]:
        now = f"{current[name]['model'] or '-'} ({points(current[name]['tolerance'])})"
        print(f"| {name} | " + " | ".join(table[name]["model"] or "-" for table in uniform) + f" | {now} |")
    return EXIT_OK


def parse_points(text):
    try:
        value = float(text)
    except ValueError:
        return None
    return int(value) if value.is_integer() else value


def set_or_drop(settings, key, value):
    if value is None:
        settings.pop(key, None)
    else:
        settings[key] = value


def apply_tolerance(settings, values, config, lower):
    word = values[-1]
    value = parse_points(word)
    if len(values) > 2 or (word != DEFAULT_WORD and (value is None or value < 0)):
        return TOLERANCE_USAGE
    if len(values) == 1:
        set_or_drop(settings, GENERAL_TOLERANCE, value)
        return None
    category = values[0]
    if category not in config["categories"]:
        return f"No such category: {category}. Categories: {', '.join(config['categories'])}."
    own = settings.get(CATEGORY_TOLERANCES)
    own = dict(own) if isinstance(own, dict) else {}
    if word == DEFAULT_WORD and category not in lower[CATEGORY_TOLERANCES]:
        own.pop(category, None)
    else:
        own[category] = value
    set_or_drop(settings, CATEGORY_TOLERANCES, own or None)
    return None


def warn_unless_ignored(path):
    if path == USER_CONFIG_FILE:
        return
    try:
        ignored = subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=path.parent,
                                 capture_output=True).returncode
    except OSError:
        return
    if ignored == 1:
        print(f"{path.name} is not ignored by git here: add it to .gitignore to keep it personal.")


def show_tolerances(config, target):
    print(f"General tolerance: {points(config[GENERAL_TOLERANCE])}")
    own = own_tolerances(config)
    if own:
        print("Own tolerance: " + ", ".join(f"{category} {points(value)}" for category, value in own.items()))
    else:
        print("No category has a tolerance of its own.")
    print_unknown_tolerances(config)
    print(f"Your settings file for this project: {target}" + ("" if target.is_file() else " (not created yet)"))
    day, survey = latest_survey(cache_dir())
    if survey is not None:
        print_routing(compute_routing(survey, config), config, day)
    return EXIT_OK


def command_tolerance(arguments):
    target = personal_file()
    if not arguments.values:
        return show_tolerances(load_config(), target)
    settings = read_settings(target) if target.is_file() else {}
    problem = apply_tolerance(settings, arguments.values, load_config(), load_config(ignored=target))
    if problem:
        print(problem, file=sys.stderr)
        return EXIT_REFUSED
    target.parent.mkdir(parents=True, exist_ok=True)
    write_json(target, settings)
    print(f"Saved in {target}.")
    warn_unless_ignored(target)
    return show_tolerances(load_config(), target)


def command_switch(arguments):
    directory = cache_dir()
    (directory / SWITCH_FILE).write_text(arguments.command, encoding="utf-8")
    if arguments.command == SWITCH_ON:
        print("Model routing is on for this machine.")
    else:
        print_disabled()
    return EXIT_OK


def command_claim(_arguments):
    directory = cache_dir()
    if not is_enabled(directory, load_config()):
        print_disabled()
        return EXIT_DISABLED
    claim = active_claim(directory)
    if claim is not None:
        print(f"The survey was already claimed at {claim:%H:%M}.")
        return EXIT_CLAIMED
    claim_file(directory).write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    print("The survey is claimed for this session.")
    return EXIT_OK


def command_needed(_arguments):
    config = load_config()
    print(json.dumps({"collected": today(), "aliases": config["aliases"], "benchmarks": config["benchmarks"]},
                     ensure_ascii=False, indent=2))
    return EXIT_OK


def command_ingest(arguments):
    config = load_config()
    try:
        survey = json.loads(sys.stdin.read())
        validate(survey, config)
    except (json.JSONDecodeError, InvalidSurvey) as error:
        print(f"Survey rejected: {error}", file=sys.stderr)
        return EXIT_REFUSED
    directory = cache_dir()
    _, previous_survey = latest_survey(directory, before=today())
    previous = compute_routing(previous_survey, config) if previous_survey else None
    routing = compute_routing(survey, config)
    write_json(survey_file(directory, today()), survey)
    changes = describe_changes(previous, routing)
    with (directory / JOURNAL_FILE).open("a", encoding="utf-8") as journal:
        journal.write(json.dumps({"date": today(), "tokens": arguments.tokens, "changes": changes},
                                 ensure_ascii=False) + "\n")
    claim_file(directory).unlink(missing_ok=True)
    print_routing(routing, config, today())
    print("Changes: " + ("; ".join(changes) if changes else "none"))
    for note in survey.get("notes", []):
        print(f"Note: {note}")
    return EXIT_OK


def launch_needs_model(tool_input, config, directory):
    if tool_input.get("model") or tool_input.get("subagent_type") == FORK_AGENT:
        return False
    if not config["require_model"] or not is_enabled(directory, config):
        return False
    _, survey = latest_survey(directory)
    if survey is None:
        return False
    return all(decision["model"] for decision in compute_routing(survey, config)["categories"].values())


def command_guard(_arguments):
    try:
        event = json.loads(sys.stdin.read())
    except json.JSONDecodeError:
        return EXIT_OK
    if not isinstance(event, dict) or event.get("tool_name") not in SUBAGENT_TOOLS:
        return EXIT_OK
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict) or not launch_needs_model(tool_input, load_config(), cache_dir()):
        return EXIT_OK
    print("model-routing: this subagent is launched without a `model`. Run "
          f"`python3 -I {Path(__file__).resolve()} status`, pick the category that matches what the agent will do, "
          "and call the Agent tool again with that category's model in `model` (model-routing skill, section 2).",
          file=sys.stderr)
    return EXIT_REFUSED


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="print the routing table and whether a survey is due")
    simulate = commands.add_parser("simulate", help="print each category's model at other tolerances, "
                                                    "on the latest survey")
    simulate.add_argument("tolerances", nargs="+", type=float, help="tolerances to compare, in points")
    tolerance = commands.add_parser("tolerance", help="show or set your own tolerance, overall or for one category")
    tolerance.add_argument("values", nargs="*", help="<points>, <category> <points>, <category> default, or default")
    commands.add_parser(SWITCH_ON, help="turn model routing on for this machine")
    commands.add_parser(SWITCH_OFF, help="turn model routing off for this machine")
    commands.add_parser("claim", help="claim the survey for this session")
    commands.add_parser("needed", help="list the aliases and benchmarks the survey must cover")
    ingest = commands.add_parser("ingest", help="read the survey JSON on standard input and store it")
    ingest.add_argument("--tokens", type=int, help="tokens used by the survey subagent")
    commands.add_parser("guard", help="hook entry point: refuse a subagent launched without a model "
                                      "(reads the PreToolUse event on standard input)")
    handlers = {"status": command_status, "simulate": command_simulate, "tolerance": command_tolerance,
                SWITCH_ON: command_switch, SWITCH_OFF: command_switch, "claim": command_claim,
                "needed": command_needed, "ingest": command_ingest, "guard": command_guard}
    arguments = parser.parse_args()
    try:
        sys.exit(handlers[arguments.command](arguments))
    except InvalidSettings as error:
        print(f"Invalid settings: {error}", file=sys.stderr)
        sys.exit(EXIT_SETTINGS)


if __name__ == "__main__":
    main()
