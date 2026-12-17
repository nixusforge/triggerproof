"""Run trigger tests and turn observations into pass/fail results."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from .adapters import Observation
from .skill import Skill
from .spec import TriggerSpec

SHOULD = "should_trigger"
SHOULD_NOT = "should_not_trigger"


@dataclass
class PromptResult:
    prompt: str
    kind: str  # SHOULD or SHOULD_NOT
    runs: int = 0
    fired: int = 0  # runs where the target skill fired
    errors: List[str] = field(default_factory=list)
    others: Counter = field(default_factory=Counter)  # other skills that fired instead
    not_loaded: bool = False  # the agent never listed the target skill
    passed: bool = False

    @property
    def completed(self) -> int:
        return self.runs - len(self.errors)

    @property
    def rate(self) -> Optional[float]:
        return self.fired / self.completed if self.completed else None


@dataclass
class SkillResult:
    skill: str
    agent: str
    prompts: List[PromptResult] = field(default_factory=list)
    cost_usd: float = 0.0
    cost_known: bool = True

    @property
    def passed(self) -> bool:
        return bool(self.prompts) and all(p.passed for p in self.prompts)


def judge(result: PromptResult, spec: TriggerSpec) -> bool:
    if result.not_loaded or result.rate is None:
        return False
    if result.kind == SHOULD:
        return result.rate >= spec.min_trigger_rate
    return result.rate <= spec.max_false_rate


def run_skill(target: Skill, workspace_skills: Sequence[Skill], spec: TriggerSpec, adapter,
              runs: Optional[int] = None,
              progress: Optional[Callable[[str, int, int, Observation], None]] = None) -> SkillResult:
    """Run every prompt of a spec against one skill.

    workspace_skills is everything installed for the run (the target plus its
    neighbours), so a wrong-skill trigger shows up as a collision.
    """
    n = runs or spec.runs
    out = SkillResult(skill=target.name, agent=adapter.name)
    cases = [(p, SHOULD) for p in spec.should_trigger] + [(p, SHOULD_NOT) for p in spec.should_not_trigger]
    for prompt, kind in cases:
        result = PromptResult(prompt=prompt, kind=kind)
        for i in range(n):
            obs = adapter.run(prompt, workspace_skills)
            result.runs += 1
            if obs.cost_usd is None:
                out.cost_known = False
            else:
                out.cost_usd += obs.cost_usd
            if obs.skills_loaded is not None and target.name not in obs.skills_loaded:
                result.not_loaded = True
            if obs.error:
                result.errors.append(obs.error)
            elif obs.fired(target.name):
                result.fired += 1
            else:
                for other in obs.skills_invoked:
                    result.others[other] += 1
            if progress:
                progress(prompt, i + 1, n, obs)
        result.passed = judge(result, spec)
        out.prompts.append(result)
    return out


def summary_counts(results: Sequence[SkillResult]) -> Dict[str, int]:
    prompts = [p for r in results for p in r.prompts]
    return {
        "skills": len(results),
        "skills_passed": sum(r.passed for r in results),
        "prompts": len(prompts),
        "prompts_passed": sum(p.passed for p in prompts),
    }
