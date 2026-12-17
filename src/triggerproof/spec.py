"""Load and validate a skill's triggers.toml test file.

Example:

    runs = 3                      # how many times to try each prompt
    min_trigger_rate = 0.8        # should_trigger prompts must fire at least this often
    max_false_rate = 0.2          # should_not_trigger prompts may fire at most this often

    should_trigger = [
      "Quiz me on my flashcards",
    ]
    should_not_trigger = [
      "Write a Python function that reverses a list",
    ]
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

SPEC_FILE = "triggers.toml"
MAX_RUNS = 20


class SpecError(Exception):
    """Raised for a missing or malformed triggers.toml."""


@dataclass
class TriggerSpec:
    should_trigger: List[str] = field(default_factory=list)
    should_not_trigger: List[str] = field(default_factory=list)
    runs: int = 3
    min_trigger_rate: float = 0.8
    max_false_rate: float = 0.2


def _prompts(data: dict, key: str) -> List[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(p, str) and p.strip() for p in value):
        raise SpecError(f"'{key}' must be a list of non-empty strings")
    if len(set(value)) != len(value):
        raise SpecError(f"'{key}' contains the same prompt twice")
    return list(value)


def _rate(data: dict, key: str, default: float) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise SpecError(f"'{key}' must be a number from 0 to 1")
    return float(value)


def parse_spec(data: dict) -> TriggerSpec:
    known = {"runs", "min_trigger_rate", "max_false_rate", "should_trigger", "should_not_trigger"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise SpecError(f"unknown keys: {', '.join(unknown)}")
    spec = TriggerSpec(
        should_trigger=_prompts(data, "should_trigger"),
        should_not_trigger=_prompts(data, "should_not_trigger"),
        min_trigger_rate=_rate(data, "min_trigger_rate", 0.8),
        max_false_rate=_rate(data, "max_false_rate", 0.2),
    )
    runs = data.get("runs", 3)
    if isinstance(runs, bool) or not isinstance(runs, int) or not 1 <= runs <= MAX_RUNS:
        raise SpecError(f"'runs' must be a whole number from 1 to {MAX_RUNS}")
    spec.runs = runs
    if not spec.should_trigger and not spec.should_not_trigger:
        raise SpecError("add at least one prompt to should_trigger or should_not_trigger")
    overlap = set(spec.should_trigger) & set(spec.should_not_trigger)
    if overlap:
        raise SpecError(f"prompt listed as both should and should not trigger: {sorted(overlap)[0]!r}")
    return spec


def load_spec(skill_dir: Path) -> TriggerSpec:
    path = skill_dir / SPEC_FILE
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise SpecError(f"no {SPEC_FILE} in {skill_dir}") from None
    except tomllib.TOMLDecodeError as exc:
        raise SpecError(f"{path}: {exc}") from None
    return parse_spec(data)


TEMPLATE = '''# Trigger tests for this skill. Run with: triggerproof run {path}
runs = 3
min_trigger_rate = 0.8
max_false_rate = 0.2

# Prompts a user might type when they need this skill.
should_trigger = [
  "TODO: a request this skill should handle",
  "TODO: the same need, worded differently",
]

# Nearby requests this skill should NOT pick up.
should_not_trigger = [
  "TODO: a related request that belongs to another skill",
  "TODO: an unrelated everyday request",
]
'''
