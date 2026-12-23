# triggerproof

**Will your agent use the right skill?** Write requests that should load a skill and similar requests that should leave it alone. Check the files for free, then decide whether you want a real agent to try those requests.

[Try a prompt](#which-skill-should-load) · [Start offline](#free-offline-quick-start) · [Fix a broken example](guides/offline.md)

## Which skill should load?

A skill is a folder of instructions. The short description at the top of `SKILL.md` helps the agent decide when to use it. A request like "Where do I start with statistics?" once missed the planning skill in [Study Companion Skills](https://github.com/nixusforge/study-companion-skills).

Try the distinction yourself. One skill plans what to learn (`build-curriculum`). The other helps you practise now (`study-session`). Which would you want for each request?

- "I'm new to SQL. What should I learn first?"
- "Quiz me on yesterday's SQL flashcards."
- "Write a shopping list."

<details>
<summary>Reveal the intended choices</summary>

| Request | Expected choice | Reason |
|---|---|---|
| Where to start | `build-curriculum` | The learner wants a sequence. |
| Quiz me | `study-session` | The learner wants practice now. |
| Shopping list | Neither | Both skills can stay quiet. |

These are proposed test cases. Only a live run can show what the agent actually chose. A skill can load and still give a poor answer.

</details>

## Free offline quick start

You need Python 3.11 or newer and an extracted copy of this repository. No package install, API key, account or network connection is needed once you have both. Open a terminal in the folder containing `src` and `skills`.

**Windows PowerShell**

```powershell
py -3 --version
Push-Location .\src
try {
    py -3 -m triggerproof check ..\skills
} finally {
    Pop-Location
}
```

**macOS or Linux**

```bash
python3 --version
(cd src && python3 -m triggerproof check ../skills)
```

Look for a summary starting with `checked`. It counts skills, errors and warnings. This command reads the bundled [skill](skills/write-trigger-tests/SKILL.md) and [test requests](skills/write-trigger-tests/triggers.toml). It never sends them to an agent.

[Walk through a failing check and fix it](guides/offline.md) with the same commands. The guide includes Windows setup and a path for your own skill.

## Put expectations next to the skill

For the quiz skill, save a file named `triggers.toml` beside `study-session/SKILL.md`. Here's how the exercise translates into a test.

```toml
should_trigger = [
  "Quiz me on yesterday's SQL flashcards.",
  "Can we practise what I studied yesterday?",
]

should_not_trigger = [
  "I'm new to SQL. What should I learn first?",
  "Write a shopping list.",
]
```

The SQL planning request is the useful near miss. It shares the subject with the quiz but asks for different help. Include both kinds of request before you change the description.

## Choose a command

| Command | What you learn | Uses a live agent? |
|---|---|---|
| `check PATH` | Are the name, folder, description and test file consistent? Similar descriptions can raise a warning. | No |
| `init SKILL_DIR` | Creates a starter `triggers.toml`. Replace the sample prompts. | No |
| `diff BEFORE.json AFTER.json` | Which prompts improved or regressed between saved reports? | No |
| `run PATH` | How often did the target skill load for each prompt? Which other skill loaded instead? | Yes, charges may apply |

A check with warnings can succeed. Errors fail the check. The command returns `0` for success, `1` for a failed check, failed test or regression, and `2` for usage or setup errors.

## Optional installation

For a reusable `triggerproof` command, run `python3 -m pip install .` in a virtual environment at the repository root. On Windows use `python -m pip install .` inside the activated environment. Installation can download build tools. The offline quick start skips this step.

## Optional live testing

**Live runs use a real agent and can cost money.** The default is Claude Code. Add `--agent codex` or `--agent antigravity` to test there instead. You need an authenticated installation. Use only prompts and skill contents you're comfortable sharing with the agent. The offline exercise above is complete without this step.

After installing the command, use these steps to compare a description change. Choose unused filenames for your reports.

```bash
triggerproof check skills
triggerproof run skills --json before.json
# Edit the description. Keep the same prompts and settings.
triggerproof run skills --json after.json
triggerproof diff before.json after.json
```

- Each attempt uses a temporary workspace. By default neighbouring skills are present so you can see competing choices. Use `--isolated` to try the target alone.
- `runs` controls repetitions. `min_trigger_rate` is the minimum share of completed attempts that must load the target for a positive prompt. `max_false_rate` caps that share for a negative prompt. See the [bundled settings](skills/write-trigger-tests/triggers.toml).
- Read the errors as well as the rates. Failed agent calls are excluded from the rate. A prompt with no completed attempts fails. If the agent's startup list omits the target, check discovery before tuning the description.
- A change from passing to failing counts as a regression. Inspect new and removed prompts separately. Selection can vary across runs and doesn't measure the quality of the answer.

## Free static checks in GitHub Actions

```yaml
- uses: actions/checkout@v4
- uses: nixusforge/triggerproof@main
  with:
    path: skills
    check-only: "true"
```

Keep `check-only` set to `"true"` to skip live calls. See [action.yml](action.yml) for the inputs.

## Tests and contributions

On macOS or Linux, run `python3 -m unittest discover -s tests -v` from the repository root. The adapter tests use a temporary executable in place of Claude Code. On Windows, run that suite in Linux through WSL. The offline quick start works directly in PowerShell.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the adapter interface and test guidelines.

## Follow the build

I share the requests my skills miss and what I try next on [Instagram @nixusforge](https://www.instagram.com/nixusforge/).

## License

[MIT](LICENSE)
