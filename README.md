# Model routing for Claude Code subagents

A [Claude Code](https://code.claude.com) skill that picks the model of every subagent (haiku, sonnet, opus or fable)
from **public benchmarks collected once a day**, by task category: for each kind of task, it keeps **the cheapest
model whose score is within a few points of the best**.

- Once a day, the first session that launches a subagent has the published benchmark results and prices collected
  by a dedicated subagent, in the background.
- `route.py` validates that survey, links together tables that do not compare the same models, and computes a table:
  task category → model.
- Before every subagent, Claude puts the task in a category and launches the agent with the table's model. The
  message that carries the call says so: `Model: opus (coding, table of 2026-12-01)`.
- The table overrides the `model:` written in agent files and the model rules of other skills.
- Each developer can turn routing off on their machine: `/model-routing off`, and back on with `/model-routing on`.

```mermaid
flowchart TD
    A["Claude is about to launch a subagent"] --> B{"route.py status"}
    B -- "0: today's table" --> E["Put the task<br/>in a category"]
    B -- "3: today's survey is due" --> C["Run today's survey<br/>in the background"]
    C -- "meanwhile: yesterday's table" --> E
    B -- "4: survey running<br/>in another session" --> E
    B -- "5: routing turned off<br/>on this machine" --> Z["No model imposed:<br/>the agent file's model"]
    E --> F["Category's model<br/>in the table"]
    F --> G["Agent launched with that model"]
```

> Not affiliated with Anthropic. Benchmark figures belong to their publishers; the skill only reads public pages.

## Install

### Requirements

- Claude Code, with subagents (the Agent tool's `model` parameter accepts the aliases listed in `config.json`).
- Python 3.8 or later, standard library only.
- Web access for the daily survey subagent (WebFetch / WebSearch).

### 1. Get the skill

For every project on your machine (user-level skill):

```bash
git clone https://github.com/yaatsukaa/claude-model-routing.git ~/.claude/skills/model-routing
```

For a single project, shared with its team (project-level skill, committed with the project):

```bash
git clone https://github.com/yaatsukaa/claude-model-routing.git .claude/skills/model-routing
rm -rf .claude/skills/model-routing/.git
```

The folder must be named `model-routing`, like the skill. Claude Code picks it up at the next session start.

### 2. Make it a rule

A skill is loaded when its description matches the task; to make sure it runs before *every* subagent, add these
lines to a `CLAUDE.md`: `~/.claude/CLAUDE.md` for all your projects, or the project's `CLAUDE.md` for its team.

```markdown
## Subagent models

Before every Agent tool call (forks excepted), follow the `model-routing` skill: it picks the subagent's model from
a daily table built on public benchmarks, by task category, and overrides the `model:` of agent files and the model
rules of other skills. A skill never pins `model:` in its front matter: it names its category instead.
```

### 3. First run

```bash
python3 ~/.claude/skills/model-routing/route.py status
```

It answers `No routing table yet. Today's survey is due.` (exit code 3). The next time Claude launches a subagent, it
runs the survey first; you can also trigger it with `/model-routing refresh`. Claude Code asks before running
`route.py` the first time; answer "Yes, and don't ask again" to allow it for good.

To try the computation offline, with the example survey and a throwaway cache:

```bash
cd ~/.claude/skills/model-routing
MODEL_ROUTING_CACHE_DIR=/tmp/model-routing-try python3 route.py ingest < examples/survey-2026-12-01.json
MODEL_ROUTING_CACHE_DIR=/tmp/model-routing-try python3 route.py simulate 2 3 5
```

## Usage

| Command | Effect |
|---|---|
| `route.py status` | prints today's table and the tokens of recent surveys; exit code 0 (table of the day), 3 (survey due), 4 (survey running elsewhere), 5 (routing off) |
| `route.py simulate 2 3 5` | prints each category's model at these tolerances, on the latest survey |
| `route.py off` / `route.py on` | turns routing off or on for this machine (all sessions, projects and worktrees) |
| `route.py claim`, `needed`, `ingest` | used by Claude during the daily survey |
| `/model-routing refresh` | asks Claude to run today's survey now |
| `/model-routing off`, `/model-routing on` | same as `route.py off` / `on`, from a session |

Surveys, the journal of tokens and the on/off switch are cached per user in `~/.cache/claude-model-routing/`
(`$XDG_CACHE_HOME` is honored; `$MODEL_ROUTING_CACHE_DIR` overrides the location). One survey a day serves every
project and worktree of the machine.

## Configuration

Everything is in `config.json`. To keep local settings across `git pull`, copy it to `config.local.json` (ignored by
git): when that file exists, it is read instead.

| Key | Meaning |
|---|---|
| `enabled_by_default` | routing state when the machine has no on/off switch yet |
| `tolerance_points` | a model is kept if its score is within this many points of the best; the cheapest such model wins |
| `min_coverage` | share of a category's weight a model must have scores on to be a candidate |
| `aliases` | model aliases the Agent tool accepts, from cheapest to most expensive |
| `benchmarks` | benchmark IDs, units (`%` or `elo`) and labels; the survey collects exactly these |
| `categories` | task categories: a description (used by Claude to classify a task) and benchmark weights |

The table is always computed from the latest survey and the current configuration, so a change applies at once,
without a new survey. Run `route.py simulate` before changing the tolerance.

To add a benchmark, add it to `benchmarks` with its unit, then give it a weight in the categories it measures; the
next survey collects it. To add a category, give it a description that says what the agent does and a set of
weights.

## How the model is chosen

### 1. Sources

Every figure comes from a page read on the day of the survey, and its URL is stored with the value. No figure from
memory, and a score only counts for the exact model version an alias points to that day.

| Source | What it gives |
|---|---|
| Anthropic documentation: models overview, pricing | the model ID behind each alias, its input and output prices |
| Model announcements on anthropic.com/news | FrontierCode, CursorBench, OSWorld, Humanity's Last Exam, AA-Briefcase; each announcement compares the new model with one or two others |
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
single table at a single setting comparing at least two models. `route.py` rejects it when a source is missing, a
unit or a value is out of range, or a table shares no model with the previous ones; the gap goes back to the same
subagent, and nobody fixes a figure by hand. When publishers change the benchmarks they report, the survey says so
(benchmarks published but not listed, sources that no longer answer) and Claude suggests an update of `config.json`.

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
| web-research | reads and synthesizes web pages, including the daily survey | HLE 0.4 · GDPval-AA 0.3 · AA-Briefcase 0.3 |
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
to get it makes little sense.

### 4. Example table

Prices, in dollars per million tokens, and the table computed from the example survey
([`examples/survey-2026-12-01.json`](examples/survey-2026-12-01.json), collected on 1 December 2026 from the pages it
cites):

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

The same survey at other tolerances (`route.py simulate 2 3 5`):

| Category | 2 pts | 3 pts | 5 pts |
|---|---|---|---|
| coding | fable | opus | opus |
| review | fable | opus | opus |
| planning | fable | opus | opus |
| exploration | opus | opus | opus |
| tooling | sonnet | sonnet | sonnet |
| browser | fable | opus | sonnet |
| web-research | opus | sonnet | sonnet |
| writing | sonnet | sonnet | sonnet |

### 5. Updates and frequency

- **Once a day per machine.** The table is valid for the day. The first session of the day that launches a
  subagent sees it is out of date, claims the survey for two hours (other sessions do not run it again) and runs it
  in the background; meanwhile, yesterday's table applies.
- **Shared by the machine.** The cache is per user, read by every session, project and worktree.
- **On failure** (no web access, survey rejected), yesterday's table stays; the claim expires after two hours so
  that another session can retry.
- **Settings** in `config.json`: tolerance, weights, benchmarks, minimum coverage, default switch. A change applies
  at the next `status`, without a new survey.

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

A skill must not pin `model:` in its front matter, which would ignore the daily table. A skill that needs a given
level of model starts its body with:

```
Model: category tooling of the model-routing skill; without routing: haiku
```

When the table gives that category the session's model, the session follows the skill itself; otherwise it hands
the skill to a subagent with that model and relays its questions to the user. With routing off, the "without
routing" model applies.

## Cost

The survey costs one subagent per day per machine: in our runs, about 150,000 to 250,000 tokens, on the
`web-research` model of the table. `status` prints the tokens of recent surveys. Launching a subagent costs one
line, but its model follows the table: the narrower the tolerance, the more categories go to an expensive model.

## Limitations

- Benchmarks are published at a high reasoning effort, while subagents run at the default effort.
- Writing has no direct benchmark: it is estimated through office work (GDPval-AA, AA-Briefcase).
- Some announcements measure different subsets of a benchmark (OSWorld): linking only reads gaps inside each table,
  but two different settings are still compared.
- The routing is only as good as what publishers release: when a model is missing from a benchmark, the category is
  decided on the benchmarks every candidate has.
- A fork always inherits the session's model; when a category calls for another model, Claude launches a fresh
  agent instead.

## Uninstall

1. Delete the skill folder (`~/.claude/skills/model-routing` or `.claude/skills/model-routing`).
2. Remove the "Subagent models" lines from your `CLAUDE.md`.
3. Give back a `model:` to the skills you converted to a category (their "without routing" model).
4. Optionally delete the cache, `~/.cache/claude-model-routing/`.

## Development

```bash
python3 -m unittest discover -s tests -v
```

## Related projects

- [tkellogg/model-selection](https://github.com/tkellogg/model-selection): ranks models for a subagent from the
  Artificial Analysis API and leaves the final choice to the agent.
- [gearbox](https://github.com/Adityaraj0421/gearbox): routes subagent model and effort from a hand-written
  complexity policy, with escalation after failures.

## License

[MIT](LICENSE)
