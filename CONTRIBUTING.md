# Contributing

Thanks for helping. Issues and pull requests are welcome.

## Setup

```bash
git clone https://github.com/nixusforge/triggerproof
cd triggerproof
python3 -m unittest discover -s tests -v
```

There are no dependencies to install, and the tests make no network calls.

## Adding an agent adapter

Claude Code, Codex CLI and Antigravity CLI are supported. Adapters for other agents are welcome.
An adapter lives in `src/triggerproof/adapters.py`. Command-line agents can extend `CliAdapter`. It needs three things:

1. `name`: the value users pass to `--agent`.
2. `check_available()`: raise `AdapterError` with an install hint if the agent's
   CLI is missing.
3. `run(prompt, skills) -> Observation`: install the given skills into a fresh
   temporary workspace where that agent looks for them, send the prompt
   headlessly, and record which skills the agent loaded. Stop as soon as a skill
   loads. Disable tools that write files, run commands or reach the network.

Then register it in `ADAPTERS`. Please include:

- a test against a fake executable, like `ClaudeAdapterTests`
- a recorded, sanitized event fixture from a real run, with no paths or IDs from
  your machine
- a note in the README on how the agent discovers skills

## Guidelines

- Keep the core standard-library only.
- Every behaviour change needs a test.
- Keep output wording plain and short.
