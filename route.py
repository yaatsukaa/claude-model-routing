#!/usr/bin/env python3
"""Model routing table for Claude Code subagents.

A subagent collects public benchmark results and prices once a day; this script validates that survey, chains
tables that only compare some of the models, and picks for each task category the cheapest model whose score is
within `tolerance_points` of the best. Surveys are cached per user, so one survey a day serves every project and
worktree. The table is always computed from the latest survey and the current configuration: editing the
configuration takes effect immediately, without a new survey. Standard library only.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
CONFIG_FILE = SKILL_DIR / "config.json"
LOCAL_CONFIG_FILE = SKILL_DIR / "config.local.json"
CACHE_DIR_VARIABLE = "MODEL_ROUTING_CACHE_DIR"
UNIT_PERCENT = "%"
UNIT_ELO = "elo"
ELO_SCALE = 400
EXIT_OK = 0
EXIT_INVALID = 2
EXIT_STALE = 3
EXIT_CLAIMED = 4
EXIT_DISABLED = 5
CLAIM_VALIDITY = timedelta(hours=2)
JOURNAL_SHOWN = 7
SURVEY_PREFIX = "survey-"
JOURNAL_FILE = "journal.jsonl"
SWITCH_FILE = "switch"
SWITCH_ON = "on"
SWITCH_OFF = "off"


class InvalidSurvey(Exception):
    pass


def load_config():
    path = LOCAL_CONFIG_FILE if LOCAL_CONFIG_FILE.exists() else CONFIG_FILE
    with path.open(encoding="utf-8") as config_file:
        return json.load(config_file)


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


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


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


def decide(weights, tables, prices, config):
    priced = [alias for alias in config["aliases"] if alias in prices]
    candidates = [alias for alias in priced if coverage(weights, tables, [alias]) >= config["min_coverage"]]
    while candidates and coverage(weights, tables, candidates) < config["min_coverage"]:
        candidates.remove(max(candidates, key=lambda removed: coverage(
            weights, tables, [alias for alias in candidates if alias != removed])))
    excluded = [alias for alias in priced if alias not in candidates]
    if not candidates:
        return {"model": None, "scores": {}, "benchmarks": [], "reason": "insufficient data"}
    return choose(candidates, excluded, weights, tables, prices, config)


def choose(candidates, excluded, weights, tables, prices, config):
    common = [benchmark for benchmark in weights
              if all(alias in tables.get(benchmark, {}) for alias in candidates)]
    total_weight = sum(weights[benchmark] for benchmark in common)
    scores = {alias: round(sum(tables[benchmark][alias] * weights[benchmark] for benchmark in common)
                           / total_weight, 1)
              for alias in candidates}
    best = max(candidates, key=lambda alias: (scores[alias], [-price for price in price_key(prices, alias)]))
    threshold = scores[best] - config["tolerance_points"]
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
        "tolerance_points": config["tolerance_points"],
        "aliases": prices,
        "tables": {benchmark: {alias: round(value, 1) for alias, value in values.items()}
                   for benchmark, values in tables.items()},
        "categories": {name: decide(category["benchmarks"], tables, prices, config)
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


def print_routing(routing, config, day):
    aliases = ", ".join(f"{alias} = {info['model_id']}" for alias, info in routing["aliases"].items())
    print(f"Table of {day} ({aliases}); tolerance {routing['tolerance_points']:g} pts")
    for name, category in config["categories"].items():
        decision = routing["categories"][name]
        print(f"- {name} -> {decision['model'] or '-'}: {category['description']}")
        print(f"    {decision['reason']}")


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
    print_journal(directory)
    if day == today():
        return EXIT_OK
    claim = active_claim(directory)
    if claim is not None:
        print(f"Today's survey has been in progress in another session since {claim:%H:%M}.")
        return EXIT_CLAIMED
    print("Today's survey is due.")
    return EXIT_STALE


def command_simulate(arguments):
    config = load_config()
    day, survey = latest_survey(cache_dir())
    if survey is None:
        print("No survey in the cache.", file=sys.stderr)
        return EXIT_STALE
    tables = [compute_routing(survey, {**config, "tolerance_points": tolerance})["categories"]
              for tolerance in arguments.tolerances]
    print(f"Survey of {day}; configured tolerance: {config['tolerance_points']:g} pts")
    print("| Category | " + " | ".join(f"{tolerance:g} pts" for tolerance in arguments.tolerances) + " |")
    print("|---|" + "---|" * len(arguments.tolerances))
    for name in config["categories"]:
        print(f"| {name} | " + " | ".join(table[name]["model"] or "-" for table in tables) + " |")
    return EXIT_OK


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
        print(f"Today's survey was already claimed at {claim:%H:%M}.")
        return EXIT_CLAIMED
    claim_file(directory).write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    print("Today's survey is claimed for this session.")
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
        return EXIT_INVALID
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="print the routing table and whether today's survey is done")
    simulate = commands.add_parser("simulate", help="print each category's model at other tolerances, "
                                                    "on the latest survey")
    simulate.add_argument("tolerances", nargs="+", type=float, help="tolerances to compare, in points")
    commands.add_parser(SWITCH_ON, help="turn model routing on for this machine")
    commands.add_parser(SWITCH_OFF, help="turn model routing off for this machine")
    commands.add_parser("claim", help="claim today's survey for this session")
    commands.add_parser("needed", help="list the aliases and benchmarks the survey must cover")
    ingest = commands.add_parser("ingest", help="read the survey JSON on standard input and store it")
    ingest.add_argument("--tokens", type=int, help="tokens used by the survey subagent")
    handlers = {"status": command_status, "simulate": command_simulate, SWITCH_ON: command_switch,
                SWITCH_OFF: command_switch, "claim": command_claim, "needed": command_needed,
                "ingest": command_ingest}
    arguments = parser.parse_args()
    sys.exit(handlers[arguments.command](arguments))


if __name__ == "__main__":
    main()
