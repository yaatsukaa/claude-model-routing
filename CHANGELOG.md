# Changelog

## 0.2.0

- Packaged as a Claude Code plugin: `/plugin marketplace add yaatsukaa/claude-model-routing`, then
  `/plugin install model-routing@claude-model-routing`. The skill moves to `skills/model-routing/`.
- New setting `refresh_interval_days` (7 by default): a survey is due once the latest one is that old, instead of
  every day. A survey is also due when the settings list a benchmark the latest survey did not collect.
- Settings in layers: the shipped `config.json`, then `~/.claude/model-routing.json`, then the project's
  `.claude/model-routing.json` (or the file named by `$MODEL_ROUTING_CONFIG`). Each top-level key of an override
  file replaces the default's. `config.local.json` is no longer read.
- Settings are checked when they are loaded: a weight on an unknown benchmark, or an interval below one day, stops
  the command with exit code 6 and the reason.
- A survey must list every configured benchmark, with `"sources": []` when nothing is published.
- Plugin hook on the Agent tool (`route.py guard`): refuses a subagent launched without a `model` while routing is
  on and the table gives a model to every category. `require_model: false` turns it off.
- Agent `benchmark-survey`, limited to reading the web, for the survey.
- Commands `/model-routing:status`, `/model-routing:refresh`, `/model-routing:on`, `/model-routing:off`.
- `route.py --version`. Tests run on every push.

## 0.1.0

- First release, as a standalone skill: daily survey, chaining of partial tables, choice of the cheapest model
  within `tolerance_points` of the best per task category, per-machine on/off switch.
