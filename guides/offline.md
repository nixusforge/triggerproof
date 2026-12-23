# Catch a contradictory prompt offline

A single request can slip into both lists in `triggers.toml`. Try that mistake in a fresh practice folder, then fix it. All the commands here stay local.

## Get ready

1. Download the [triggerproof repository](https://github.com/nixusforge/triggerproof) with **Code**, then **Download ZIP**, and extract it. If you already have the source, use that copy.
2. Find the folder containing `src`, `skills` and `README.md`. On Windows, open that folder in File Explorer, type `powershell` in the address bar and press Enter. On macOS or Linux, open a terminal in the same folder.
3. Check `py -3 --version` on Windows or `python3 --version` on macOS or Linux. You need [Python](https://www.python.org/downloads/) 3.11 or newer. If your Windows command is `python` and it reports a suitable version, use that in place of `py -3`.
4. Run the [bundled check](../README.md#free-offline-quick-start) first. Once Python and the files are in place, you can disconnect.

## Set up the exercise

Create a new folder called `practice` beside `src`, then a folder named `study-session` inside it. Use a separate extracted copy if those files already exist. Save these two files as plain UTF-8 text. On Windows, choose **All files** in the Save As dialog so the names don't gain a `.txt` ending.

**`practice/study-session/SKILL.md`**

```markdown
---
name: study-session
description: Use when a learner wants to practise flashcards or answer questions now.
---

Ask one question at a time and wait for the learner's answer.
```

**`practice/study-session/triggers.toml`** (deliberately broken)

```toml
should_trigger = ["Quiz me on my flashcards."]
should_not_trigger = ["Quiz me on my flashcards."]
```

This is a small example for checking the files. The [full study skills](https://github.com/nixusforge/study-companion-skills) also include planning and review scheduling.

## Run the check

Start at the repository root. Pick the block for your system.

**Windows PowerShell**

```powershell
Push-Location .\src
try {
    py -3 -m triggerproof check ..\practice
} finally {
    Pop-Location
}
```

**macOS or Linux**

```bash
(cd src && python3 -m triggerproof check ../practice)
```

Expect an error containing `prompt listed as both should and should not trigger`. A request cannot serve as both a positive and a negative test for the same skill.

## Fix it

Keep the first request. Change the second to a planning request that mentions flashcards. Your practice `triggers.toml` should now read as follows.

```toml
should_trigger = ["Quiz me on my flashcards."]
should_not_trigger = ["Help me plan a course with starter flashcards."]
```

Run the same check again. The contradiction should be gone. If you still see an error, check the folder name, spelling, file extensions and quotes. Passing the check means the files are ready to try. It gives no evidence about the choices a live agent will make.

## Check your own skill

In the commands above, replace `..\practice` or `../practice` with the full path to a folder containing `SKILL.md`. Put double quotes around paths containing spaces. You can also give the parent folder to check several skills together.

- **No SKILL.md found**. Check the path. If your skills live in a hidden folder such as `.claude`, point directly at its `skills` directory.
- **Name mismatch**. Compare the `name` field with the folder containing `SKILL.md`.
- **Missing triggers.toml**. Start with the corrected example in a new file beside `SKILL.md` and rewrite both prompts for your own task.
- **Description warning**. Check that the description says when to use the skill. This wording check is a heuristic. Review the sentence yourself before changing it.

[Return to the command guide](../README.md#choose-a-command).
