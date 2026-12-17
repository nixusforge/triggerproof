"""Find skills, parse SKILL.md frontmatter, and run free static checks.

The frontmatter parser handles the YAML subset that SKILL.md files use in
practice (plain, quoted and block scalars, plus nested maps that are skipped),
so the package needs no third-party YAML library.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
NAME_MAX = 64
DESCRIPTION_MAX = 1024
COMPATIBILITY_MAX = 500
# Pairs of descriptions sharing at least this share of content words are flagged.
OVERLAP_WARN = 0.5

_STOPWORDS = frozenset(
    """a an and are as at be by for from has have how i if in into is it its of on or
    that the this to use used uses using when where which who will with you your
    user users ask asks wants want skill skills""".split()
)


class SkillError(Exception):
    """Raised when a SKILL.md cannot be read or parsed."""


@dataclass
class Skill:
    path: Path  # the skill directory
    name: str
    description: str
    fields: Dict[str, str] = field(default_factory=dict)

    @property
    def dir_name(self) -> str:
        return self.path.name


@dataclass
class Finding:
    level: str  # "error" or "warning"
    skill: str
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.skill}: {self.message}"


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        inner = value[1:-1]
        return inner.replace("''", "'") if value[0] == "'" else inner.replace('\\"', '"')
    return value


def parse_frontmatter(text: str) -> Dict[str, str]:
    """Return top-level scalar fields from a SKILL.md frontmatter block."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillError("SKILL.md must start with a '---' frontmatter line")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise SkillError("frontmatter has no closing '---' line") from None

    fields: Dict[str, str] = {}
    body = lines[1:end]
    i = 0
    while i < len(body):
        line = body[i]
        if not line.strip() or line.lstrip().startswith("#") or line[0] in " \t":
            i += 1
            continue
        if ":" not in line:
            raise SkillError(f"cannot parse frontmatter line: {line!r}")
        key, _, raw = line.partition(":")
        key, raw = key.strip(), raw.strip()
        # Gather indented continuation lines.
        cont: List[str] = []
        j = i + 1
        while j < len(body) and (not body[j].strip() or body[j][0] in " \t"):
            cont.append(body[j])
            j += 1
        while cont and not cont[-1].strip():
            cont.pop()

        if raw in ("|", "|-", "|+", ">", ">-", ">+"):
            stripped = [c.strip() for c in cont]
            fields[key] = ("\n" if raw.startswith("|") else " ").join(stripped).strip()
        elif raw == "":
            # A nested map such as `metadata:`; keep only that it exists.
            fields[key] = ""
        else:
            parts = [raw] + [c.strip() for c in cont if c.strip()]
            fields[key] = _unquote(" ".join(parts))
        i = j
    return fields


def load_skill(skill_dir: Path) -> Skill:
    md = skill_dir / "SKILL.md"
    try:
        text = md.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SkillError(f"no SKILL.md in {skill_dir}") from None
    fields = parse_frontmatter(text)
    return Skill(
        path=skill_dir,
        name=fields.get("name", ""),
        description=fields.get("description", ""),
        fields=fields,
    )


def discover(root: Path) -> List[Path]:
    """Return skill directories under root (root itself if it holds a SKILL.md)."""
    root = root.resolve()
    if (root / "SKILL.md").is_file():
        return [root]
    found = sorted({p.parent for p in root.rglob("SKILL.md")})
    return [p for p in found if not any(part.startswith(".") for part in p.relative_to(root).parts)]


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOPWORDS and len(w) > 2}


def overlap(a: str, b: str) -> float:
    """Jaccard similarity of the content words of two descriptions."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def check_skill(skill: Skill) -> List[Finding]:
    out: List[Finding] = []
    label = skill.name or skill.dir_name
    name = skill.name
    if not name:
        out.append(Finding("error", label, "missing required 'name'"))
    else:
        if len(name) > NAME_MAX:
            out.append(Finding("error", label, f"name is {len(name)} characters (max {NAME_MAX})"))
        if not NAME_RE.match(name):
            out.append(Finding(
                "error", label,
                "name must use lowercase letters, digits and single hyphens, "
                "and must not start or end with a hyphen",
            ))
        if name != skill.dir_name:
            out.append(Finding("error", label, f"name does not match its folder name '{skill.dir_name}'"))

    desc = skill.description
    if not desc:
        out.append(Finding("error", label, "missing required 'description'"))
    else:
        if len(desc) > DESCRIPTION_MAX:
            out.append(Finding("error", label, f"description is {len(desc)} characters (max {DESCRIPTION_MAX})"))
        if len(desc) < 40:
            out.append(Finding("warning", label, "description is very short; agents may not know when to use it"))
        if not re.search(r"\b(use|used|invoke|trigger)\w*\b.{0,40}\b(when|for|if)\b|\bwhen (the )?user", desc, re.I):
            out.append(Finding("warning", label, "description does not say when to use the skill"))

    compat = skill.fields.get("compatibility")
    if compat is not None and len(compat) > COMPATIBILITY_MAX:
        out.append(Finding("error", label, f"compatibility is {len(compat)} characters (max {COMPATIBILITY_MAX})"))
    return out


def check_overlaps(skills: List[Skill], threshold: float = OVERLAP_WARN) -> List[Finding]:
    out: List[Finding] = []
    for i, a in enumerate(skills):
        for b in skills[i + 1:]:
            score = overlap(a.description, b.description)
            if score >= threshold:
                out.append(Finding(
                    "warning", a.name or a.dir_name,
                    f"description overlaps {score:.0%} with '{b.name or b.dir_name}'; they may trigger on the same prompts",
                ))
    return out


def find_skill(skills: List[Skill], name: str) -> Optional[Skill]:
    return next((s for s in skills if s.name == name or s.dir_name == name), None)
