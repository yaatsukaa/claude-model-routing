---
name: model-routing
description: "Picks the Claude model (haiku, sonnet, opus, fable) of every subagent, and of skills that name a model category, from public benchmarks collected once a day and weighted by task category: the cheapest model within a few points of the best (tolerance set in config.json). Overrides the `model:` of agent files and the model rules of other skills. Apply before every Agent tool call except forks, when a skill's body starts with \"Model: category …\", and on \"benchmark survey\", \"which model for this subagent\", \"turn model routing on/off\". Not for the session model, nor for reasoning effort."
user-invocable: true
argument-hint: "[refresh|on|off]"
---

# Subagent model routing

A subagent's model is chosen from what public benchmarks measure for its task category, at the best
quality/cost ratio: among the models within `tolerance_points` (`config.json`) of the best score, the cheapest. The
benchmark survey runs once a day, triggered by the first session that launches a subagent.

This choice overrides any other: the `model:` of an agent file, or a model rule written in another skill. Each
developer can turn routing on or off on their machine (§ 1).

`<skill-dir>` below is this skill's base directory, shown when the skill loads (for example
`~/.claude/skills/model-routing`).

## 1. Once per session

```bash
python3 -I "<skill-dir>/route.py" status
```

The script reads the per-user cache (`~/.cache/claude-model-routing/`, or `$MODEL_ROUTING_CACHE_DIR`), shared by
every project and worktree, and prints the table, the categories and the tokens spent on recent surveys.

| Exit code | Meaning | Next |
|---|---|---|
| 0 | today's table | apply it |
| 3 | no table, or an older one | run the survey (§ 3); meanwhile, use the printed table if there is one |
| 4 | survey in progress in another session | use the printed table, even an older one |
| 5 | routing turned off on this machine | impose no `model`; § 2 for skills that name their category |

Keep the table in mind for the session: run `status` again only when the date or `config.json` has changed.

### Turning routing on or off

```bash
python3 -I "<skill-dir>/route.py" off
python3 -I "<skill-dir>/route.py" on
```

Or `/model-routing off` and `/model-routing on`. The switch lives in the cache, so it applies to every session,
project and worktree of the machine, from the next `status`. Without a switch, `enabled_by_default` in `config.json`
decides. When off, this skill does nothing: agents keep their `model:`, other skills their model rules, and no
survey runs.

## 2. Before every subagent

1. Put the task in a category according to what the agent will do, not its type: a `general-purpose` agent that
   edits code is in `coding`. A mixed task takes the category of the part that writes or decides.
2. Pass the category's model in the `model` parameter of the Agent call, even when the agent file or another skill
   names a different one.
3. In the message that carries the call, write one line: `Model: <alias> (<category>, table of <date>)`.

- Category without a model ("insufficient data") or no table: do not pass `model`; the agent keeps its `model:` or
  inherits the session's. Say so in the same line.
- Routing off (exit code 5): no `model` and no `Model:` line, except for a skill that names its category (below).
- A fork always inherits the session's model and ignores `model`. When the category calls for another model, launch
  a fresh agent with a complete brief instead of a fork.
- Reasoning effort is not set here: only on explicit request from the user, a CLAUDE.md or a skill.

### Skills that name their category

A skill must not pin `model:` in its front matter, which would ignore the daily table. A skill that needs a given
level of model starts its body with:

```
Model: category <category> of the model-routing skill; without routing: <alias>
```

When such a skill is invoked, by the user or as a step of another skill, its model is the table's model for that
category. With routing off, no table, or "insufficient data": its "without routing" model, or the session's model
when the line gives none.

- That model is the session's: the session follows the skill itself.
- Another model: the session hands the skill to a `general-purpose` subagent with that model (`Model:` line as
  above, except when routing is off), passing the invocation's arguments and the path of the SKILL.md to follow.
  Whatever the skill must ask the user (approving a mapping, agreeing to a fix) comes back in the subagent's result;
  the session asks it, then sends the answer to the same subagent.

A subagent that follows such a skill, including an agent that preloads it (`skills:` in its file), runs it itself
without launching another subagent.

## 3. Today's survey

On exit code 3 from `status`, or on `/model-routing refresh`:

1. `route.py claim` claims today's survey. Exit code 4: another session is on it; exit code 5: routing is off.
   Stop there in both cases.
2. `route.py needed` gives the aliases and the benchmarks to collect, with their units.
3. A `general-purpose` subagent, with the `web-research` model of the latest table (`sonnet` without a table),
   receives the brief below and that list. It runs in the background when a table lets the session go on meanwhile.
4. Its JSON goes to the script unchanged, with the subagent's total tokens when its result reports them:

   ```bash
   python3 -I "<skill-dir>/route.py" ingest --tokens <n> <<'EOF'
   <JSON>
   EOF
   ```

   The script validates the survey, stores it, and prints the table with the categories whose model changed. Exit
   code 2: survey rejected, the message says why; send the gap back to the same subagent, never fix a figure
   yourself.

Without web access, or without a readable source, yesterday's table stays; the claim expires after two hours so that
another session can retry. Say so in one line.

Benchmark publishers change what they report from one model generation to the next. When the survey's `notes`
report benchmarks missing from the list, or a category falls to "insufficient data", suggest to the user an update
of `config.json` (benchmarks, weights) and of the source list below.

### Survey brief

- For each alias: the model ID it points to today, and its input and output prices ($ per million tokens), read in
  Anthropic's documentation.
- For each benchmark, one or more sources. A source is a single table, at a single setting, comparing at least two
  aliases. The first one covers the most aliases; another one is added only to bring in a missing alias, and shares
  at least one alias with the sources already listed. One source covering all aliases is enough.
- Two versions of the same benchmark family may go under one ID when a model links them; the `label` gives the
  version and setting of each table.
- A score only counts for the exact model version the alias points to, never for a previous version. Not found: the
  benchmark keeps `"sources": []`.
- No figure from memory: every value comes from a page read today, whose URL is the `source`.
- In `notes`: any benchmark published for at least three of the current models but missing from the list, with what
  it measures and its unit; any listed source that no longer answers or gives nothing useful; any figure to confirm.
- Return only this JSON, each benchmark in the unit given by `needed`:

  ```json
  {"collected": "YYYY-MM-DD",
   "aliases": {"sonnet": {"model_id": "claude-sonnet-…", "price_in": 0.0, "price_out": 0.0, "source": "https://…"}},
   "scores": {"frontiercode": {"unit": "%", "sources": [
     {"source": "https://…", "label": "version, setting", "values": {"sonnet": 0.0, "opus": 0.0}},
     {"source": "https://…", "label": "version, setting", "values": {"opus": 0.0, "fable": 0.0}}]}},
   "notes": ["…"]}
  ```

Useful sources, most reliable first:

- Anthropic: https://platform.claude.com/docs/en/about-claude/models/overview,
  https://platform.claude.com/docs/en/about-claude/pricing, and the announcement of each current model on
  https://www.anthropic.com/news (each one compares the new model with one or two other Claude models).
- Leaderboards: https://www.tbench.ai/leaderboard, https://arcprize.org/leaderboard,
  https://artificialanalysis.ai/evaluations (FrontierCode, GDPval-AA, AA-Briefcase), https://cursor.com/evals.

## 4. How the table is computed

`route.py` chains the sources of a benchmark one after the other: it only reads the gaps inside each table and
shifts them onto the model the table shares with the previous ones. An Elo rating becomes a win rate, in %, against
the leading model. It then compares the candidates on the benchmarks they all have, weighted by category; a model
without scores on half of the category's weight is left out. It keeps the cheapest (output price, then input price)
of the models within `tolerance_points` of the best.

Categories, weights, tolerance, minimum coverage, aliases and the default switch are set in `config.json`, or in
`config.local.json` when it exists, never in the script. `status` always computes the table from the latest survey
and the current configuration: a change applies at once, without a new survey. Before changing the tolerance,
`route.py simulate 2 3 5` prints each category's model at each of these values.

## 5. Cost

A survey costs one subagent per day and per machine, about 150,000 to 250,000 tokens; `status` prints the tokens of
recent surveys. Launching a subagent costs one line, but its model follows the table: the narrower the tolerance,
the more categories go to an expensive model. A skill that names its category costs one more subagent start when
its model is not the session's.
