# Model routing for Claude Code subagents

A [Claude Code](https://code.claude.com) plugin that picks the model of every subagent (haiku, sonnet, opus or
fable) from **public benchmarks**, by task category: for each kind of task, it keeps **the cheapest model whose
score is within a few points of the best**.

- Every week by default, the first session that launches a subagent has the published benchmark results and prices
  collected by a dedicated subagent, in the background.
- `route.py` validates that survey, links together tables that do not compare the same models, and computes a table:
  task category → model.
- Before every subagent, Claude puts the task in a category and launches the agent with the table's model. The
  message that carries the call says so: `Model: opus (coding, table of 2026-12-01)`.
- The table overrides the `model:` written in agent files and the model rules of other skills.
- Each developer chooses how much quality to trade for cost, overall or for one task category, to fit their own
  quota: `/model-routing:tolerance 5`, `/model-routing:tolerance review 2`.
- Each developer can turn routing off on their machine with `/model-routing:off`, and back on with
  `/model-routing:on`.

```mermaid
flowchart TD
    A["Claude is about to launch a subagent"] --> B{"route.py status"}
    B -- "0: table up to date" --> E["Put the task<br/>in a category"]
    B -- "3: a survey is due" --> C["Run the survey<br/>in the background"]
    C -- "meanwhile: previous table" --> E
    B -- "4: survey running<br/>in another session" --> E
    B -- "5: routing turned off<br/>on this machine" --> Z["No model imposed:<br/>the agent file's model"]
    E --> F["Category's model<br/>in the table"]
    F --> G["Agent launched with that model"]
```

> Not affiliated with Anthropic. Benchmark figures belong to their publishers; the plugin only reads public pages.

## Install

Requirements: Claude Code with subagents, Python 3.9 or later (standard library only), and web access for the
survey subagent.

```
/plugin marketplace add yaatsukaa/claude-model-routing
/plugin install model-routing@claude-model-routing
```

Or from a terminal:

```bash
claude plugin marketplace add yaatsukaa/claude-model-routing
claude plugin install model-routing@claude-model-routing
```

The plugin brings:

| Component | Role |
|---|---|
| Skill `model-routing` | the procedure Claude follows: read the table, classify the task, pass the model, run the survey when it is due |
| Agent `benchmark-survey` | the survey subagent; it can only read the web, so a hostile page cannot make it run a command or read a file |
| Hook on the Agent tool | refuses a subagent launched without a `model` while routing is on, and tells Claude how to pick one |
| Commands | `/model-routing:status`, `/model-routing:refresh`, `/model-routing:tolerance`, `/model-routing:on`, `/model-routing:off` |

Nothing else is needed: at the next subagent, Claude runs the first survey. To say it in a `CLAUDE.md` as well, for
readers of the project:

```markdown
## Subagent models

Every subagent's model comes from the `model-routing` plugin: a table built on public benchmarks, by task category.
It overrides the `model:` of agent files and the model rules of other skills. A skill never pins `model:` in its
front matter: it names its category instead.
```

### For a whole team

Commit this in the project's `.claude/settings.json`; Claude Code then offers the plugin to everyone who opens the
project:

```json
{
  "extraKnownMarketplaces": {
    "claude-model-routing": {"source": {"source": "github", "repo": "yaatsukaa/claude-model-routing"}}
  },
  "enabledPlugins": {"model-routing@claude-model-routing": true}
}
```

Team settings (categories, default tolerance, refresh interval) go in `.claude/model-routing.json`, committed with
the project. Each developer can still set their own tolerance for the project, in a file that is not committed: see
[Settings](#settings).

### Without the plugin system

The skill folder is self-contained. Copy `skills/model-routing/` to `~/.claude/skills/model-routing/` (personal) or
to `.claude/skills/model-routing/` (project), or keep a copy of a tagged release inside your own skill and call its
`route.py`. In that case there is no hook and no dedicated survey agent: the skill falls back on a
`general-purpose` agent for the survey.

### Try it offline

With the example survey and a throwaway cache:

```bash
git clone https://github.com/yaatsukaa/claude-model-routing.git && cd claude-model-routing/skills/model-routing
MODEL_ROUTING_CACHE_DIR=/tmp/model-routing-try python3 route.py ingest < examples/survey-2026-12-01.json
MODEL_ROUTING_CACHE_DIR=/tmp/model-routing-try python3 route.py simulate 2 3 5
```

## Usage

| Command | Effect |
|---|---|
| `/model-routing:status` | prints the table, the tokens of recent surveys, and whether a survey is due |
| `/model-routing:refresh` | runs the survey now, without waiting for it to be due |
| `/model-routing:tolerance` | shows your tolerances; with `5`, `review 2` or `review default`, changes them |
| `/model-routing:off`, `/model-routing:on` | turns routing off or on for this machine (all sessions, projects and worktrees) |

Behind them, `route.py`:

| Command | Effect |
|---|---|
| `route.py status` | exit code 0 (table up to date), 3 (survey due), 4 (survey running elsewhere), 5 (routing off), 6 (invalid settings) |
| `route.py simulate 2 3 5` | prints each category's model at these tolerances, next to the one it has now |
| `route.py tolerance` | shows or sets your own tolerance, overall or for one category |
| `route.py off`, `route.py on` | the on/off switch |
| `route.py claim`, `needed`, `ingest` | used by Claude during a survey |
| `route.py guard` | the hook's entry point |

Surveys, the journal of tokens and the on/off switch are cached per user in `~/.cache/claude-model-routing/`
(`$XDG_CACHE_HOME` is honored; `$MODEL_ROUTING_CACHE_DIR` overrides the location). One survey serves every project
and worktree of the machine.

## Settings

Nothing is set in the plugin's own files. Settings are read from up to four JSON files; each file wins, key by key,
over the ones above it in this table:

| File | Whose | What goes in it |
|---|---|---|
| `skills/model-routing/config.json`, in the plugin | shipped defaults | every key; never edited, a plugin update replaces it |
| `~/.claude/model-routing.json` | yours, for every project | your usual tolerance |
| `.claude/model-routing.json` in the project, committed | the team's | categories that name the project's own agents, the team's default tolerance |
| `.claude/model-routing.local.json` in the project, not committed | yours, for this project | your tolerance in this project |

- The project file is searched from the working directory upwards. `$MODEL_ROUTING_CONFIG` names another file to use
  in its place; the local file then sits next to that file, with `.local` before `.json`.
- In a git worktree, the local file of the main worktree is read as well, so one local file serves every worktree of
  the clone.
- Add the local file to the project's `.gitignore`; `route.py tolerance` says so when it is not ignored.
- A key written in a file replaces the value from the files above it. One exception:
  `tolerance_points_by_category` adds up across files, category by category, and `null` removes the tolerance a file
  above gave a category.

### Fit the routing to your quota

The tolerance is how many points below the best score a model may be and still be chosen; the cheapest such model
wins. A wider tolerance sends more categories to cheaper models, a narrower one buys the last points of quality.
`tolerance_points` applies to every category; `tolerance_points_by_category` gives the categories it names a
tolerance of their own, and the others keep the general one.

```json
{
  "tolerance_points": 5,
  "tolerance_points_by_category": {
    "review": 2,
    "planning": 2
  }
}
```

With this file, review and planning stay within 2 points of the best model, and every other category may go 5
points below it. On the example survey, review and planning go to fable and browser goes down to sonnet.

You do not have to write the file by hand:

| Command | Effect |
|---|---|
| `/model-routing:tolerance` | shows the tolerances in force, the file that holds yours, and the resulting table |
| `/model-routing:tolerance 5` | sets your general tolerance |
| `/model-routing:tolerance review 2` | gives one category a tolerance of its own |
| `/model-routing:tolerance review default` | gives the category back the value from the files above, or the general tolerance |
| `/model-routing:tolerance default` | gives the general tolerance back the value from the files above |

These commands write your own file: the local file of the project when the project has a settings file,
`~/.claude/model-routing.json` otherwise. From a terminal, the same with `route.py tolerance …`.

To choose values, `route.py simulate 2 3 5` prints the model each category would get at each of these tolerances,
next to the one it has now:

| Category | 2 pts | 3 pts | 5 pts | Now |
|---|---|---|---|---|
| coding | fable | opus | opus | opus (3 pts) |
| review | fable | opus | opus | opus (3 pts) |
| planning | fable | opus | opus | opus (3 pts) |
| exploration | opus | opus | opus | opus (3 pts) |
| tooling | sonnet | sonnet | sonnet | sonnet (3 pts) |
| browser | fable | opus | sonnet | opus (3 pts) |
| web-research | opus | sonnet | sonnet | sonnet (3 pts) |
| writing | sonnet | sonnet | sonnet | sonnet (3 pts) |

The table is always computed from the latest survey and the current settings, so a change applies at once, without
a new survey.

### All keys

| Key | Default | Meaning |
|---|---|---|
| `tolerance_points` | 3 | general tolerance: a model is kept if its score is within this many points of the best |
| `tolerance_points_by_category` | none | tolerance of the categories it names, in place of the general one: `{"review": 2}` |
| `refresh_interval_days` | 7 | days between two surveys; `/model-routing:refresh` runs one at any time |
| `min_coverage` | 0.5 | share of a category's weight a model must have scores on to be a candidate |
| `enabled_by_default` | true | routing state on a machine that has no on/off switch yet |
| `require_model` | true | whether the hook refuses an Agent call without a `model` |
| `aliases` | haiku, sonnet, opus, fable | model aliases the Agent tool accepts |
| `benchmarks` | 8 benchmarks | benchmark IDs, units (`%` or `elo`) and labels; the survey collects exactly these |
| `categories` | 8 categories | task categories: a description used by Claude to classify a task, and benchmark weights |

A file may hold any of these keys; a key starting with `_`, such as `_comment`, is ignored. A tolerance given to a
category that does not exist in the project is ignored, and `status` says so: a personal file can serve several
projects with different categories. A survey is due, whatever its age, when the settings list a benchmark it did not
collect.

To add a benchmark, copy the `benchmarks` block into the project file, add the new one with its unit, and give it a
weight in the categories it measures. To rename or add categories, write the `categories` block in the project
file: give each one a description that says what the agent does, and a set of weights.

## How the model is chosen

### 1. Sources

Every figure comes from a page read on the day of the survey, and its URL is stored with the value. No figure from
memory, and a score only counts for the exact model version an alias points to that day.

| Source | What it gives |
|---|---|
| Anthropic documentation: models overview, pricing | the model ID behind each alias, its input and output prices |
| Model announcements on anthropic.com/news | OSWorld, Humanity's Last Exam and others; each announcement compares the new model with one or two others |
| tbench.ai | Terminal-Bench |
| arcprize.org | ARC-AGI-2 |
| artificialanalysis.ai | FrontierCode, GDPval-AA, AA-Briefcase |
| cursor.com/evals | CursorBench |

| Benchmark | What it measures | Unit |
|---|---|---|
| Terminal-Bench | agent tasks carried out in a terminal | % solved |
| FrontierCode | real tasks on a code repository, out-of-scope edits penalized | % solved |
| CursorBench | code-editing tasks | % solved |
| OSWorld | tasks on a graphical desktop | % solved |
| Humanity's Last Exam, with tools | expert-level questions | % correct |
| ARC-AGI-2 | abstract reasoning on unseen grids | % solved |
| GDPval-AA | economically valuable office work | Elo |
| AA-Briefcase | producing office documents | Elo |

The subagent returns a JSON document: the prices of each alias, and for each benchmark one or more sources, each a
single table at a single setting comparing at least two models. `route.py` rejects it when a benchmark is missing, a
unit or a value is out of range, or a table shares no model with the previous ones; the gap goes back to the same
subagent, and nobody fixes a figure by hand. When publishers change the benchmarks they report, the survey says so
(benchmarks published but not listed, sources that no longer answer) and Claude suggests an update of the settings.

### 2. Linking the tables

Announcements often compare only two models, not always at the same setting, so figures from two tables cannot be
used as they are. `route.py` only reads the **gaps inside a table** and carries them over to a common scale, table
after table, through the model each new table shares with the previous ones.

Example, OSWorld, from three announcements that each use a different subset:

```mermaid
flowchart LR
    subgraph T1["Fable announcement: reference"]
        o1["opus 87.2"]
        f1["fable 89.3"]
    end
    subgraph T2["Sonnet announcement"]
        s2["sonnet 80.1"]
        o2["opus 81.8"]
    end
    subgraph T3["Haiku announcement"]
        h3["haiku 72.4"]
        s3["sonnet 83.9"]
    end
    o2 -. "opus in common:<br/>shift + 5.4" .-> o1
    s3 -. "sonnet in common:<br/>shift + 1.6" .-> s2
    T1 & T2 & T3 --> R["Common scale<br/>fable 89.3 · opus 87.2<br/>sonnet 80.1 + 5.4 = 85.5<br/>haiku 72.4 + 1.6 = 74.0"]
```

In the Sonnet announcement, sonnet is 1.7 points behind opus; on the reference scale, where opus scores 87.2,
sonnet therefore scores 85.5. The Haiku announcement then places haiku 11.5 points behind sonnet: 74.0.

An Elo rating becomes a win rate against the leading model, in %: `100 / (1 + 10^((best Elo − Elo) / 400))`. The
leader is worth 50%, a model 100 points behind it 36%.

### 3. Choosing the model

Each subagent task falls into a category, according to what the agent does rather than its type: a general-purpose
agent that edits code is in `coding`. A mixed task takes the category of the part that writes or decides.

| Category | What the agent does | Benchmarks and weights |
|---|---|---|
| coding | writes or modifies code | FrontierCode 0.4 · Terminal-Bench 0.4 · CursorBench 0.2 |
| review | reads and judges (diff, tests, a finding) | FrontierCode 0.35 · Terminal-Bench 0.25 · HLE 0.2 · ARC-AGI-2 0.2 |
| planning | reasons before writing (plan, architecture, root cause) | ARC-AGI-2 0.35 · HLE 0.35 · FrontierCode 0.3 |
| exploration | searches and reads code without judging it | Terminal-Bench 0.6 · FrontierCode 0.4 |
| tooling | chains deterministic tools | Terminal-Bench 1 |
| browser | drives a user interface | OSWorld 1 |
| web-research | reads and synthesizes web pages, including the survey itself | HLE 0.4 · GDPval-AA 0.3 · AA-Briefcase 0.3 |
| writing | writes without code | GDPval-AA 0.5 · AA-Briefcase 0.5 |

```mermaid
flowchart TD
    A["Benchmarks of the category<br/>and their weights"] --> B["Candidates: models with scores<br/>on at least half of the weight"]
    B --> C["Score of each candidate:<br/>weighted mean over the benchmarks<br/>all candidates have"]
    C --> D["Threshold = best score − tolerance"]
    D --> E["Candidates above the threshold"]
    E --> F["The cheapest of them:<br/>output price, then input price"]
```

Example, review: fable scores 69.0, so with a 3-point tolerance the threshold is 66.0. Opus, at 66.9, clears it and
costs half as much per output token: review goes to opus.

Why a tolerance of 3 points by default: Terminal-Bench, the only leaderboard here that publishes its standard error,
reports about ±3 points per model. A smaller gap is often measurement noise, and paying for a more expensive model
to get it makes little sense. The tolerance can be changed, overall or for one category:
[Fit the routing to your quota](#fit-the-routing-to-your-quota).

### 4. Example table

Prices, in dollars per million tokens, and the table computed from the example survey
([`examples/survey-2026-12-01.json`](skills/model-routing/examples/survey-2026-12-01.json), collected on
1 December 2026 from the pages it cites):

| Alias | Input | Output |
|---|---|---|
| haiku | 0.10 | 0.50 |
| sonnet | 2 | 10 |
| opus | 4 | 20 |
| fable | 8 | 40 |

| Category | haiku | sonnet | opus | fable | Chosen (3 pts) |
|---|---|---|---|---|---|
| coding | 42.4 | 54.8 | 58.8 | **61.1** | opus |
| review | 42.2 | 58.4 | 66.9 | **69.0** | opus |
| planning | 43.4 | 59.9 | 72.0 | **74.5** | opus |
| exploration | 40.7 | 56.7 | 60.4 | **62.0** | opus |
| tooling | 40.0 | 63.9 | **65.8** | **65.8** | sonnet |
| browser | 74.0 | 85.5 | 87.2 | **89.3** | opus |
| web-research | 35.0 | 54.6 | 56.4 | **56.7** | sonnet |
| writing | 20.1 | 48.0 | **48.8** | 45.1 | sonnet |

[Fit the routing to your quota](#fit-the-routing-to-your-quota) shows the same survey at other tolerances.

### 5. Updates and frequency

- **Every `refresh_interval_days`, 7 by default, per machine.** In our first two surveys, a day apart, no figure read
  from the same table had changed. The first session that launches a subagent once the survey is due claims it for
  two hours (other sessions do not run it again) and runs it in the background; meanwhile, the previous table
  applies.
- **Sooner when it matters.** Claude runs the survey at once when it sees that an alias points to a new model, and
  `status` asks for one when the settings list a benchmark the latest survey did not collect.
  `/model-routing:refresh` forces one at any time.
- **Shared by the machine.** The cache is per user, read by every session, project and worktree.
- **On failure** (no web access, survey rejected), the previous table stays; the claim expires after two hours so
  that another session can retry.

```mermaid
sequenceDiagram
    participant S as Session
    participant R as route.py
    participant A as Survey subagent
    participant W as Public pages
    S->>R: claim (2 h)
    S->>R: needed
    R-->>S: aliases and benchmarks to collect
    S->>A: brief and list
    A->>W: documentation, announcements,<br/>leaderboards
    W-->>A: prices and scores
    A-->>S: survey as JSON
    S->>R: ingest
    alt valid survey
        R-->>S: new table and<br/>categories that changed
    else rejected survey
        R-->>S: gap found
        S->>A: gap to fix
    end
```

### 6. Skills that need a model

A skill must not pin `model:` in its front matter, which would ignore the table. A skill that needs a given level of
model starts its body with:

```
Model: category tooling of the model-routing skill; without routing: haiku
```

When the table gives that category the session's model, the session follows the skill itself; otherwise it hands
the skill to a subagent with that model and relays its questions to the user. With routing off, the "without
routing" model applies.

## Cost

A survey costs one subagent per machine every `refresh_interval_days`: in our runs, about 150,000 to 250,000 tokens,
on the `web-research` model of the table. `status` prints the tokens of recent surveys. Launching a subagent costs
one line, but its model follows the table: the narrower the tolerance, the more categories go to an expensive model.

## Limitations

- Benchmarks are published at a high reasoning effort, while subagents run at the default effort.
- Writing has no direct benchmark: it is estimated through office work (GDPval-AA, AA-Briefcase).
- Some announcements measure different subsets of a benchmark (OSWorld): linking only reads gaps inside each table,
  but two different settings are still compared.
- The routing is only as good as what publishers release: when a model is missing from a benchmark, the category is
  decided on the benchmarks every candidate has.
- A fork always inherits the session's model; when a category calls for another model, Claude launches a fresh
  agent instead.
- The hook cannot tell which category a task belongs to: it only checks that a model was passed. It stays silent
  when the table has no model for some category.

## Uninstall

```
/plugin uninstall model-routing@claude-model-routing
```

Then give back a `model:` to the skills you converted to a category (their "without routing" model), and delete the
cache, `~/.cache/claude-model-routing/`, and your `model-routing.json` files if you no longer need them.

## Development

```bash
python3 -m unittest discover -s tests -v
claude plugin validate --strict .
```

The tests that cover git worktrees need `git`; they are skipped without it.

Tests run on every push ([workflow](.github/workflows/tests.yml)). Changes are listed in
[CHANGELOG.md](CHANGELOG.md).

## Related projects

- [tkellogg/model-selection](https://github.com/tkellogg/model-selection): ranks models for a subagent from the
  Artificial Analysis API and leaves the final choice to the agent.
- [gearbox](https://github.com/Adityaraj0421/gearbox): routes subagent model and effort from a hand-written
  complexity policy, with escalation after failures.

## License

[MIT](LICENSE)
