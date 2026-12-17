# triggerproof

**Prove your agent skills actually trigger.**

> **In plain words:** an agent skill is a folder of instructions (a `SKILL.md`)
> that an AI agent such as Claude Code loads when a task needs it. The agent
> decides whether to load it from one short description. If that description is
> off, the skill sits unused or fires on the wrong requests, and nothing tells you.
> triggerproof tests that decision, the way unit tests check a function.

A skill only helps if the agent loads it at the right moment. When Vercel tested a
docs skill in their agent evals, the skill [was never invoked in 56% of cases](https://vercel.com/blog/agents-md-outperforms-skills-in-our-agent-evals),
and adding it gave no improvement over having no docs at all. They also found that
small wording changes produced very different behaviour.

`triggerproof` turns "I think my skill works" into a repeatable test. You list
prompts that should load the skill and prompts that should not. triggerproof runs
each one through a real agent several times, and reports how often the skill fired,
when it fired by mistake, and when a different skill fired instead.

```
FAIL  build-curriculum  (agent: claude-code)
  FAIL expect fire       fired   1/2  Make me a 6 week plan to learn Spanish
  FAIL expect fire       fired   0/2  I want to get good at statistics for data science, where ...
  ok   expect fire       fired   2/2  Build a syllabus for learning React with about 5 hours a ...
  ok   expect stay quiet fired   0/2  Quiz me on my flashcards
         fired instead: study-session x2
```

<sub>Real output from the first run on [study-companion-skills](https://github.com/nixusforge/study-companion-skills), trimmed. See [Results on a real skill pack](#results-on-a-real-skill-pack).</sub>

## Install

Requires Python 3.11+ and, for live runs, [Claude Code](https://www.npmjs.com/package/@anthropic-ai/claude-code)
signed in or with `ANTHROPIC_API_KEY` set. No other dependencies.

```bash
pip install git+https://github.com/nixusforge/triggerproof
```

## Quick start

```bash
triggerproof init skills/my-skill       # writes skills/my-skill/triggers.toml
# edit the prompts, then:
triggerproof check skills               # free static checks, no agent calls
triggerproof run skills --model haiku   # live trigger tests
```

### Before and after a change

Save a report before you edit a description, run again after, and compare:

```bash
triggerproof run skills --json before.json
# edit the description
triggerproof run skills --json after.json
triggerproof diff before.json after.json   # exit 1 if anything regressed
```

```
write-trigger-tests
  regressed      fire         2/2 -> 0/3   How do I check that my SKILL.md description actually ...
  fixed          fire         0/2 -> 3/3   My deploy skill never seems to get used by the agent....
  fixed          fire         1/2 -> 3/3   This skill keeps firing on stuff it has nothing to do...
  new, FAILING   stay quiet     - -> 1/3   My cron job isn't firing at midnight, what's wrong?
  still passing  stay quiet   0/2 -> 0/3   Write unit tests for the parse_date function in utils.py

2 fixed, 1 regressed, 2 new, 0 removed
```

<sub>Real output, trimmed: the first rewrite of this repo's own skill fixed two prompts and quietly broke one. Without the diff, it would have looked like a win.</sub>

### triggers.toml

Put it next to `SKILL.md`:

```toml
runs = 3                  # agents are not deterministic, so each prompt runs several times
min_trigger_rate = 0.8    # should_trigger prompts must fire at least this often
max_false_rate = 0.2      # should_not_trigger prompts may fire at most this often

should_trigger = [
  "Quiz me on my flashcards",
  "I have 15 minutes, test me on what I learned yesterday",
]

should_not_trigger = [
  "Make me a 6 week plan to learn Spanish",   # a near miss: belongs to another skill
  "Write a Python function that shuffles a list",
]
```

Good tests use the words real users type, include prompts that avoid the skill's
own keywords, and include near misses that belong to neighbouring skills.

## What it checks

**`triggerproof check`** (free, offline) validates every `SKILL.md` against the
[Agent Skills specification](https://agentskills.io/specification): name format and
length, name matching its folder, description length, and whether the description
says when to use the skill. It validates each `triggers.toml`, and warns when two
skills' descriptions overlap enough to compete for the same prompts.

**`triggerproof run`** runs the trigger tests against a real agent:

- Each run happens in a fresh temporary workspace holding the skills under test.
  By default every skill in the folder is installed, so a wrong skill firing shows
  up as a collision. Use `--isolated` to install only the skill under test.
- The agent gets no tools that write files, run commands, read your files or
  reach the network. It can only decide whether to load a skill.
- The run stops as soon as a skill loads, which keeps it fast and cheap.
- If the agent never listed the skill at startup, triggerproof says so. That
  usually means a broken name or frontmatter, not a weak description.

Exit codes: `0` all passed, `1` a check or test failed, `2` usage or setup error.
Add `--json report.json` for machine-readable results. Inside GitHub Actions, a
markdown summary is written to the job summary automatically.

## Use it in CI

```yaml
- uses: actions/checkout@v4
- uses: nixusforge/triggerproof@v0.1.0
  with:
    path: skills
    model: haiku
  env:
    ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

Set `check-only: "true"` to run just the free static checks, with no key needed.

## Fix a failing skill with an agent

The repo includes an agent skill, [`write-trigger-tests`](skills/write-trigger-tests/SKILL.md),
that writes a `triggers.toml` for any skill and tunes its description until the
tests pass. Copy it into your agent's skills folder and ask: *"Why does my deploy
skill never fire?"*

## Cost

Each agent call is one short conversation that stops as soon as a skill loads.
Because runs are cut short, the agent usually does not report a cost. For scale:
one full, unstopped Claude Code conversation on Haiku cost about half a US cent in
testing, and stopped runs cost less. Use `--model haiku` and `--runs 1` while
iterating, and the default runs for the final check.

## Results on a real skill pack

Measured with Claude Code on Haiku, December 2026: about 210 live agent calls in
total. Round 0 used 2 runs per prompt; later rounds used 3. Only the skills'
`description` fields changed between rounds; test prompts were never edited to
pass. "Held-out" prompts were written before the round that tested them, to check
that a fix generalizes instead of fitting the test set.

**[study-companion-skills](https://github.com/nixusforge/study-companion-skills) / `build-curriculum`**

| Prompt | Round 0 | Round 1 | Round 2 |
|---|---|---|---|
| Make me a 6 week plan to learn Spanish | 1/2 | 3/3 | 3/3 |
| I want to get good at statistics for data science, where do I start...? | 0/2 | 3/3 | 3/3 |
| Build a syllabus for learning React with about 5 hours a week | 2/2 | 3/3 | 3/3 |
| How should I learn linear algebra in 8 weeks? | 1/2 | 1/3 | 3/3 |
| Help me prepare for the AWS Solutions Architect exam *(held out, round 1)* | | 3/3 | 3/3 |
| Where should a complete beginner start with machine learning? *(held out, round 1)* | | 0/3 | 0/3 |
| What order should I learn calculus topics in? *(held out, round 2)* | | | 3/3 |
| I start a data engineering job next month. How do I ramp up on SQL? *(held out, round 2)* | | | 3/3 |
| **Should-not prompts staying quiet** | 4/4 | 5/5 | 5/5 |

The machine-learning prompt never fired, even after the description said to use
the skill when a quick answer seems possible. Broad "where do I start" questions
seem to be answered directly. That matches Vercel's finding that agents often skip
skills they have.

**This repo / `write-trigger-tests`**

| Prompt | Round 0 | Round 1 | Round 2 |
|---|---|---|---|
| My deploy skill never seems to get used by the agent... | 0/2 | 3/3 | 3/3 |
| This skill keeps firing on stuff it has nothing to do with... | 1/2 | 3/3 | 3/3 |
| How do I check that my SKILL.md description actually makes the agent pick it up? | 2/2 | **0/3** | 3/3 |
| Claude keeps ignoring the skill I wrote... *(held out, round 1)* | | 3/3 | 3/3 |
| Is there a way to measure how often my agent actually uses each of my skills? *(held out, round 2)* | | | 0/3 |
| My cron job isn't firing at midnight *(should not; held out, round 1)* | | **1/3** | 0/3 |
| My Zapier zap fires twice for every new email *(should not; held out, round 2)* | | | 0/3 |

The other five prompts in this suite (one should-trigger, four should-not) passed
in every round.

Round 1 shows the trade-off this tool exists to catch: the new description fixed
two prompts, broke a third that used to pass, and started catching an unrelated
"firing" question. Round 2 fixed both. The last failing prompt arguably asks for
usage analytics rather than trigger testing; it stays in the suite as a known
failure.

`study-session` passed 8/8 in round 0 and 7/8 in round 1 (one miss in three runs
on one prompt) with no changes, a reminder that small samples are noisy.

## Limitations

- **Claude Code only, for now.** Adapters for Codex CLI and Gemini CLI are the
  next priority. The adapter interface is small; contributions are welcome.
- **Results are statistical.** A pass at 3 runs is evidence, not proof. Raise
  `runs` for skills that matter.
- **Triggering is not quality.** triggerproof checks that the right skill loads.
  It does not grade what the skill then produces.

## Development

```bash
python3 -m unittest discover -s tests -v
```

The tests need no network or API key. The Claude Code adapter is tested against a
fake `claude` executable, and the stream parser against events recorded from a real
Claude Code run.

## License

MIT
