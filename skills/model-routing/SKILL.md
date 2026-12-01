---
name: model-routing
description: "Picks the Claude model (haiku, sonnet, opus, fable) of every subagent, and of skills that name a model category, from public benchmarks collected periodically (every week by default) and weighted by task category: the cheapest model within a few points of the best. Overrides the `model:` of agent files and the model rules of other skills. Apply before every Agent tool call except forks, when a skill's body starts with \"Model: category …\", and on \"benchmark survey\", \"which model for this subagent\", \"turn model routing on/off\", \"change the routing tolerance\". Not for the session model, nor for reasoning effort."
user-invocable: true
argument-hint: "[refresh|on|off|tolerance [category] [points]]"
allowed-tools: Bash(python3 -I ${CLAUDE_SKILL_DIR}/route.py *)
---

# Subagent model routing

A subagent's model is chosen from what public benchmarks measure for its task category, at the best
quality/cost ratio: among the models within the tolerance of the best score, the cheapest. The tolerance is
`tolerance_points`, or the category's own value when the user or the team gave it one (§ 5). The benchmark survey is
redone every `refresh_interval_days` (7 by default), by the first session that launches a subagent once it is due.

This choice overrides any other: the `model:` of an agent file, or a model rule written in another skill. Each
developer can turn routing on or off on their machine (§ 1).

The script is `route.py`, in this skill's own folder: `python3 -I ${CLAUDE_SKILL_DIR}/route.py`, called SCRIPT
below. If that placeholder was not filled in, the folder is the base directory shown when this skill loaded.

## 1. Once per session

```bash
SCRIPT status
```

The script reads the per-user cache (`~/.cache/claude-model-routing/`, or `$MODEL_ROUTING_CACHE_DIR`), shared by
every project and worktree of the machine, and prints the table, the categories and the tokens spent on recent
surveys.

| Exit code | Meaning | Next |
|---|---|---|
| 0 | table up to date | apply it |
| 3 | no table, or a survey is due | run the survey (§ 3); meanwhile, use the printed table if there is one |
| 4 | survey in progress in another session | use the printed table |
| 5 | routing turned off on this machine | impose no `model`; § 2 for skills that name their category |
| 6 | invalid settings | show the message to the user and impose no `model` until it is fixed |

Keep the table in mind for the session. Run `status` again when the date has changed, when a settings file has
changed, or when you are no longer sure of the table (after a context compaction, for instance).

A new model release changes what an alias points to. If your environment tells you that an alias now points to a
model ID other than the one `status` prints, run the survey now (§ 3) without waiting for it to be due.

### Turning routing on or off

```bash
SCRIPT off
SCRIPT on
```

Or `/model-routing off` and `/model-routing on` (as a plugin: `/model-routing:off`, `/model-routing:on`). The switch
lives in the cache, so it applies to every session, project and worktree of the machine, from the next `status`.
Without a switch, `enabled_by_default` decides. When off, this skill does nothing: agents keep their `model:`, other
skills their model rules, and no survey runs.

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

Installed as a plugin, a hook refuses any Agent call without a `model` while routing is on and the table gives a
model to every category; its message says what to do. `require_model: false` in the settings turns that check off.

### Skills that name their category

A skill must not pin `model:` in its front matter, which would ignore the table. A skill that needs a given level of
model starts its body with:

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

## 3. Survey

On exit code 3 from `status`, or on `/model-routing refresh` (as a plugin: `/model-routing:refresh`):

1. `SCRIPT claim` claims the survey. Exit code 4: another session is on it; exit code 5: routing is off. Stop there
   in both cases.
2. `SCRIPT needed` gives the aliases and the benchmarks to collect, with their units.
3. Launch the survey agent with the `web-research` model of the latest table (`sonnet` without a table), the brief
   below and that list: the `model-routing:benchmark-survey` agent when the Agent tool lists it (it can only read
   the web), a `general-purpose` agent otherwise. It runs in the background when a table lets the session go on
   meanwhile.
4. Its JSON goes to the script unchanged, with the subagent's total tokens when its result reports them:

   ```bash
   SCRIPT ingest --tokens <n> <<'EOF'
   <JSON>
   EOF
   ```

   The script validates the survey, stores it, and prints the table with the categories whose model changed. Exit
   code 2: survey rejected, the message says why; send the gap back to the same subagent, never fix a figure
   yourself.

Without web access, or without a readable source, the previous table stays; the claim expires after two hours so
that another session can retry. Say so in one line.

Benchmark publishers change what they report from one model generation to the next. When the survey's `notes`
report benchmarks missing from the list, or a category falls to "insufficient data", suggest to the user an update
of the settings (benchmarks, weights) and of the source list below. A benchmark added to the settings makes the
next `status` ask for a survey.

### Survey brief

- For each alias: the model ID it points to today, and its input and output prices ($ per million tokens), read in
  Anthropic's documentation.
- For each benchmark, one or more sources. A source is a single table, at a single setting, comparing at least two
  aliases. The first one covers the most aliases; another one is added only to bring in a missing alias, and shares
  at least one alias with the sources already listed. One source covering all aliases is enough.
- Two versions of the same benchmark family may go under one ID when a model links them; the `label` gives the
  version and setting of each table.
- A score only counts for the exact model version the alias points to, never for a previous version. Not found: the
  benchmark keeps `"sources": []`. Every benchmark of the list appears in `scores`.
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
of the models within the category's tolerance of the best.

`status` always computes the table from the latest survey and the current settings: a change applies at once,
without a new survey.

## 5. Settings

Defaults are in `config.json`, next to the script, and are never edited in place. Each of these files, when it
exists, wins key by key over the ones before it:

1. `~/.claude/model-routing.json`: the user's settings, for every project;
2. `.claude/model-routing.json` in the project (searched from the working directory upwards), committed with it: the
   team's settings. `$MODEL_ROUTING_CONFIG` names another file to use in its place;
3. the local file next to the project file, with `.local` before `.json` (`.claude/model-routing.local.json`), not
   committed: the user's settings for this project. In a git worktree, the local file of the main worktree is read
   as well.

`tolerance_points_by_category` adds up across these files, category by category; `null` removes an entry.

When the user wants cheaper or stronger subagents, or says the routing does not fit their quota, change their
tolerance with the script rather than a file by hand:

```bash
SCRIPT tolerance                  # tolerances in force, the user's file, the resulting table
SCRIPT tolerance 5                # general tolerance
SCRIPT tolerance review 2         # one category's own tolerance
SCRIPT tolerance review default   # back to the value below; `SCRIPT tolerance default` for the general one
SCRIPT simulate 2 3 5             # each category's model at these tolerances, next to the current one
```

`tolerance` writes the user's own file: the local file when the project has a settings file, the user's file
otherwise. A wider tolerance sends more categories to cheaper models. A value for the whole team goes in the project
file, through a commit.

| Key | Meaning |
|---|---|
| `tolerance_points` | general tolerance: a model is kept if its score is within this many points of the best |
| `tolerance_points_by_category` | tolerance of the categories it names, in place of the general one |
| `refresh_interval_days` | days between two surveys (7 by default) |
| `min_coverage` | share of a category's weight a model must have scores on to be a candidate |
| `enabled_by_default` | routing state on a machine that has no on/off switch yet |
| `require_model` | whether the plugin's hook refuses an Agent call without a `model` |
| `aliases` | model aliases the Agent tool accepts |
| `benchmarks` | benchmark IDs, units (`%` or `elo`) and labels; the survey collects exactly these |
| `categories` | task categories: a description used to classify a task, and benchmark weights |

## 6. Cost

A survey costs one subagent per machine every `refresh_interval_days`, about 150,000 to 250,000 tokens; `status`
prints the tokens of recent surveys. Launching a subagent costs one line, but its model follows the table: the
narrower the tolerance, the more categories go to an expensive model. A skill that names its category costs one more
subagent start when its model is not the session's.
