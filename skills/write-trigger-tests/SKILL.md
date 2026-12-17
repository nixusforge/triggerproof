---
name: write-trigger-tests
description: Test and fix when an agent skill (a SKILL.md) gets loaded. Writes trigger tests (triggers.toml), runs them with triggerproof, and tunes the skill's description until the agent picks the skill up on the right prompts and ignores the rest. Use when an agent skill is never used, ignored or not picked up, when a skill activates on unrelated requests, or when the user wants to check or evaluate whether a SKILL.md description makes the agent use the skill. Only for agent skills, not for cron jobs, CI workflows or other scheduled or event triggers.
license: MIT
---

# Write trigger tests

A skill only helps if the agent loads it at the right moment. This skill writes
a `triggers.toml` for a skill, runs it with `triggerproof`, and improves the
skill's `description` until the results pass.

## 1. Read the skill

Read the target `SKILL.md`. Note:

- what the skill does, in one sentence
- who would ask for it, and in what words
- the nearest neighbours: other installed skills, or everyday requests, that sound
  similar but should not load it

Run the free checks first and fix any errors they report:

```bash
triggerproof check <skill-folder>
```

## 2. Write the prompts

Create `<skill-folder>/triggers.toml`:

```toml
runs = 3
min_trigger_rate = 0.8
max_false_rate = 0.2

should_trigger = [
  # 4 to 8 prompts
]
should_not_trigger = [
  # 4 to 8 prompts
]
```

Rules for `should_trigger`:

- Write prompts the way real users type: short, informal, sometimes vague.
- Vary the wording. Include at least one prompt that never uses the skill's name
  or the main keyword in its description.
- Cover each distinct job the skill does.

Rules for `should_not_trigger`:

- At least half must be **near misses**: requests in the same area that belong to a
  different skill or need no skill at all.
- Add one or two unrelated everyday requests as a baseline.
- Never repeat a `should_trigger` prompt.

## 3. Run and read the results

```bash
triggerproof run <skill-folder> --model haiku --json round0.json
```

Start with a cheap model and `--runs 1` while iterating; use the default runs for
the final check. Each line shows how often the skill fired.

- **"agent did not load this skill"**: the name, folder or frontmatter is wrong.
  Fix that before anything else.
- **A should_trigger prompt fails**: the description is missing the words or the
  situation that prompt describes.
- **A should_not_trigger prompt fails**: the description is too broad.
- **"fired instead: other-skill"**: two descriptions compete. Make each one name the
  situations that belong to it, and the ones that do not.

## 4. Improve the description

Edit only the `description` field, then run again with a new `--json` file and
compare the two rounds:

```bash
triggerproof diff round0.json round1.json
```

A rewrite that fixes two prompts can break a third. Treat any "regressed" line as
a failed round, even if the total went up. Good descriptions:

- start with what the skill does, using concrete verbs and nouns
- add "Use when ..." with the situations and phrases users actually say
- stay under 1024 characters
- name the boundary when a neighbour is close ("not for writing new flashcards")

Do not change the prompts to make a failing test pass. A test changes only when
it was wrong about what the user meant. Say so when you change one.

Stop after five rounds without progress. Report what still fails and why.

## 5. Report

Give a short summary:

1. The final pass counts, for example "should trigger 6/6, should not 5/6".
2. The description before and after.
3. Any prompt that still fails, with your best explanation.
4. The command to rerun: `triggerproof run <skill-folder>`.
