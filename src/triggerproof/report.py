"""Format results as a terminal table, JSON, or GitHub-flavoured markdown."""

from __future__ import annotations

import json
from typing import List, Sequence

from .runner import SHOULD, PromptResult, SkillResult, summary_counts


def _rate(p: PromptResult) -> str:
    return "n/a" if p.rate is None else f"{p.fired}/{p.completed}"


def _expect(p: PromptResult) -> str:
    return "fire" if p.kind == SHOULD else "stay quiet"


def _note(p: PromptResult) -> str:
    notes: List[str] = []
    if p.not_loaded:
        notes.append("agent did not load this skill (check name and frontmatter)")
    if p.others:
        notes.append("fired instead: " + ", ".join(f"{k} x{v}" for k, v in p.others.most_common()))
    if p.errors:
        notes.append(f"{len(p.errors)} run(s) errored: {p.errors[0]}")
    return "; ".join(notes)


def _short(text: str, width: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 3] + "..."


def text_report(results: Sequence[SkillResult]) -> str:
    lines: List[str] = []
    for r in results:
        lines.append(f"{'PASS' if r.passed else 'FAIL'}  {r.skill}  (agent: {r.agent})")
        for p in r.prompts:
            mark = "ok  " if p.passed else "FAIL"
            line = f"  {mark} expect {_expect(p):<10} fired {_rate(p):>5}  {_short(p.prompt)}"
            note = _note(p)
            lines.append(line + (f"\n         {note}" if note else ""))
        if r.cost_known and r.cost_usd:
            lines.append(f"  cost: ${r.cost_usd:.4f}")
        lines.append("")
    c = summary_counts(results)
    lines.append(f"{c['skills_passed']}/{c['skills']} skills passed, "
                 f"{c['prompts_passed']}/{c['prompts']} prompts passed")
    return "\n".join(lines)


def markdown_report(results: Sequence[SkillResult]) -> str:
    c = summary_counts(results)
    out = [f"## triggerproof: {c['skills_passed']}/{c['skills']} skills passed", ""]
    for r in results:
        out += [f"### {'✅' if r.passed else '❌'} `{r.skill}` ({r.agent})", "",
                "| | Expect | Fired | Prompt | Notes |", "|---|---|---|---|---|"]
        for p in r.prompts:
            prompt = _short(p.prompt, 80).replace("|", "\\|")
            note = _note(p).replace("|", "\\|")
            out.append(f"| {'✅' if p.passed else '❌'} | {_expect(p)} | {_rate(p)} | {prompt} | {note} |")
        out.append("")
    return "\n".join(out)


def json_report(results: Sequence[SkillResult]) -> str:
    return json.dumps({
        "summary": summary_counts(results),
        "skills": [{
            "skill": r.skill,
            "agent": r.agent,
            "passed": r.passed,
            "cost_usd": round(r.cost_usd, 6) if r.cost_known else None,
            "prompts": [{
                "prompt": p.prompt,
                "expect": "trigger" if p.kind == SHOULD else "no_trigger",
                "runs": p.runs,
                "fired": p.fired,
                "rate": p.rate,
                "passed": p.passed,
                "fired_instead": dict(p.others),
                "errors": p.errors,
                "skill_not_loaded": p.not_loaded,
            } for p in r.prompts],
        } for r in results],
    }, indent=2)
