"""Compare two JSON reports from `triggerproof run --json`.

Shows, prompt by prompt, what got fixed, what broke and what is new, so a
description change can be judged on evidence instead of a feeling.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

FIXED, REGRESSED, SAME_PASS, SAME_FAIL, ADDED, REMOVED = (
    "fixed", "regressed", "still passing", "still failing", "new", "removed")

Key = Tuple[str, str, str]  # skill, expect, prompt


class ReportError(ValueError):
    """A file is not a triggerproof JSON report."""


@dataclass
class Change:
    skill: str
    expect: str
    prompt: str
    status: str
    old_rate: Optional[str]
    new_rate: Optional[str]
    new_passed: Optional[bool] = None


def load_report(path: Path) -> Dict[Key, dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReportError(f"{path}: not valid JSON ({exc.msg})") from None
    if not isinstance(data, dict) or not isinstance(data.get("skills"), list):
        raise ReportError(f"{path}: not a triggerproof report (no 'skills' list); "
                          "make one with 'triggerproof run --json FILE'")
    out: Dict[Key, dict] = {}
    for s in data["skills"]:
        try:
            for p in s["prompts"]:
                out[(s["skill"], p["expect"], " ".join(p["prompt"].split()))] = p
        except (KeyError, TypeError):
            raise ReportError(f"{path}: malformed skill entry") from None
    return out


def _rate(p: Optional[dict]) -> Optional[str]:
    if p is None:
        return None
    done = p["runs"] - len(p.get("errors") or [])
    return f"{p['fired']}/{done}" if done > 0 else "n/a"


def skipped_skills(old: Dict[Key, dict], new: Dict[Key, dict]) -> List[str]:
    """Skills tested in only one of the two reports, so not comparable."""
    a, b = {k[0] for k in old}, {k[0] for k in new}
    return sorted((a - b) | (b - a))


def compare(old: Dict[Key, dict], new: Dict[Key, dict]) -> List[Change]:
    skip = set(skipped_skills(old, new))
    changes: List[Change] = []
    for key in list(old) + [k for k in new if k not in old]:
        if key[0] in skip:
            continue
        o, n = old.get(key), new.get(key)
        if o is None:
            status = ADDED
        elif n is None:
            status = REMOVED
        elif o["passed"] and not n["passed"]:
            status = REGRESSED
        elif not o["passed"] and n["passed"]:
            status = FIXED
        else:
            status = SAME_PASS if n["passed"] else SAME_FAIL
        changes.append(Change(key[0], key[1], key[2], status, _rate(o), _rate(n),
                              None if n is None else bool(n["passed"])))
    order = [REGRESSED, FIXED, SAME_FAIL, ADDED, REMOVED, SAME_PASS]
    changes.sort(key=lambda c: (c.skill, order.index(c.status)))
    return changes


def diff_report(changes: List[Change], skipped: Optional[List[str]] = None) -> str:
    lines: List[str] = []
    skill = None
    for c in changes:
        if c.skill != skill:
            skill = c.skill
            lines.append(f"{skill}")
        expect = "fire" if c.expect == "trigger" else "stay quiet"
        old = c.old_rate or "-"
        new = c.new_rate or "-"
        prompt = " ".join(c.prompt.split())
        prompt = prompt if len(prompt) <= 56 else prompt[:53] + "..."
        status = c.status
        if status == ADDED:
            status = "new, passing" if c.new_passed else "new, FAILING"
        lines.append(f"  {status:<14} {expect:<10} {old:>5} -> {new:<5} {prompt}")
    for name in skipped or []:
        lines.append(f"{name}: only in one report, not compared")
    counts = {s: sum(c.status == s for c in changes) for s in (FIXED, REGRESSED, ADDED, REMOVED)}
    lines.append("")
    lines.append(f"{counts[FIXED]} fixed, {counts[REGRESSED]} regressed, "
                 f"{counts[ADDED]} new, {counts[REMOVED]} removed")
    return "\n".join(lines)


def has_regressions(changes: List[Change]) -> bool:
    return any(c.status == REGRESSED for c in changes)
