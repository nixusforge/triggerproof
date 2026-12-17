"""triggerproof command-line interface.

    triggerproof check PATH              free static checks (no agent calls)
    triggerproof run PATH [options]      run trigger tests against a real agent
    triggerproof init SKILL_DIR          write a starter triggers.toml
    triggerproof diff OLD.json NEW.json  what a change fixed and what it broke

Exit codes: 0 all passed, 1 a check or test failed, 2 usage or setup error.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .adapters import ADAPTERS, AdapterError
from .diff import (ReportError, compare, diff_report, has_regressions, load_report,
                   skipped_skills)
from .report import json_report, markdown_report, text_report
from .runner import run_skill
from .skill import (Finding, Skill, SkillError, check_overlaps, check_skill, discover,
                    find_skill, load_skill)
from .spec import SPEC_FILE, TEMPLATE, SpecError, load_spec

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


def _load_all(root: Path) -> List[Skill]:
    dirs = discover(root)
    if not dirs:
        raise SkillError(f"no SKILL.md found under {root}")
    return [load_skill(d) for d in dirs]


def cmd_check(args: argparse.Namespace) -> int:
    skills = _load_all(Path(args.path))
    findings = []
    for s in skills:
        findings += check_skill(s)
        if not (s.path / SPEC_FILE).is_file():
            findings.append(_warn(s, f"no {SPEC_FILE}; run 'triggerproof init {s.path}' to add trigger tests"))
        else:
            try:
                load_spec(s.path)
            except SpecError as exc:
                findings.append(_err(s, str(exc)))
    findings += check_overlaps(skills)
    for f in findings:
        print(f)
    errors = sum(f.level == "error" for f in findings)
    warnings = len(findings) - errors
    print(f"checked {len(skills)} skill(s): {errors} error(s), {warnings} warning(s)")
    return EXIT_FAIL if errors else EXIT_OK


def _warn(s: Skill, msg: str) -> Finding:
    return Finding("warning", s.name or s.dir_name, msg)


def _err(s: Skill, msg: str) -> Finding:
    return Finding("error", s.name or s.dir_name, msg)


def cmd_run(args: argparse.Namespace) -> int:
    skills = _load_all(Path(args.path))
    if args.skill:
        target = find_skill(skills, args.skill)
        if target is None:
            raise SkillError(f"no skill named '{args.skill}' under {args.path}")
        targets = [target]
    else:
        targets = [s for s in skills if (s.path / SPEC_FILE).is_file()]
        if not targets:
            raise SpecError(f"no skill under {args.path} has a {SPEC_FILE}; run 'triggerproof init' first")

    broken = [f for s in targets for f in check_skill(s) if f.level == "error"]
    if broken:
        for f in broken:
            print(f, file=sys.stderr)
        raise SkillError("fix the errors above first; an agent cannot load an invalid skill")

    specs = {s.name: load_spec(s.path) for s in targets}
    adapter = ADAPTERS[args.agent](model=args.model, timeout=args.timeout)
    adapter.check_available()

    total = sum((args.runs or sp.runs) * (len(sp.should_trigger) + len(sp.should_not_trigger))
                for sp in specs.values())
    print(f"running {total} agent call(s) with {args.agent}"
          f"{' (' + args.model + ')' if args.model else ''}...", file=sys.stderr)

    def progress(prompt, i, n, obs):
        if args.quiet:
            return
        what = obs.error and "error" or (", ".join(obs.skills_invoked) or "no skill")
        print(f"  [{i}/{n}] {prompt[:50]!r} -> {what}", file=sys.stderr)

    results = []
    for t in targets:
        workspace = [t] if args.isolated else skills
        results.append(run_skill(t, workspace, specs[t.name], adapter, runs=args.runs, progress=progress))

    print(text_report(results))
    if args.json:
        Path(args.json).write_text(json_report(results) + "\n", encoding="utf-8")
    md_path = args.markdown or os.environ.get("GITHUB_STEP_SUMMARY")
    if md_path:
        with open(md_path, "a", encoding="utf-8") as fh:
            fh.write(markdown_report(results) + "\n")
    return EXIT_OK if all(r.passed for r in results) else EXIT_FAIL


def cmd_init(args: argparse.Namespace) -> int:
    skill_dir = Path(args.skill_dir)
    load_skill(skill_dir)  # fail early if it is not a skill
    path = skill_dir / SPEC_FILE
    if path.exists() and not args.force:
        print(f"{path} already exists (use --force to overwrite)", file=sys.stderr)
        return EXIT_USAGE
    path.write_text(TEMPLATE.format(path=skill_dir), encoding="utf-8")
    print(f"wrote {path}; replace the TODO prompts with real ones")
    return EXIT_OK


def cmd_diff(args: argparse.Namespace) -> int:
    old, new = load_report(Path(args.old)), load_report(Path(args.new))
    changes = compare(old, new)
    print(diff_report(changes, skipped_skills(old, new)))
    return EXIT_FAIL if has_regressions(changes) else EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="triggerproof",
                                description="Prove your agent skills actually trigger.")
    p.add_argument("--version", action="version", version=f"triggerproof {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("check", help="free static checks against the Agent Skills spec")
    c.add_argument("path", help="a skill folder, or a folder containing skills")
    c.set_defaults(func=cmd_check)

    r = sub.add_parser("run", help="run trigger tests against a real agent")
    r.add_argument("path", help="a skill folder, or a folder containing skills")
    r.add_argument("--skill", help="only test the skill with this name")
    r.add_argument("--agent", choices=sorted(ADAPTERS), default="claude-code")
    r.add_argument("--model", help="model for the agent, e.g. haiku (cheapest) or sonnet")
    r.add_argument("--runs", type=int, help="override the runs per prompt set in triggers.toml")
    r.add_argument("--timeout", type=float, default=120.0, help="seconds per agent call (default 120)")
    r.add_argument("--isolated", action="store_true",
                   help="install only the skill under test (default: install all skills found, to catch collisions)")
    r.add_argument("--json", metavar="FILE", help="also write a JSON report")
    r.add_argument("--markdown", metavar="FILE",
                   help="append a markdown report (defaults to $GITHUB_STEP_SUMMARY when set)")
    r.add_argument("-q", "--quiet", action="store_true", help="no per-run progress lines")
    r.set_defaults(func=cmd_run)

    i = sub.add_parser("init", help="write a starter triggers.toml for a skill")
    i.add_argument("skill_dir")
    i.add_argument("--force", action="store_true", help="overwrite an existing triggers.toml")
    i.set_defaults(func=cmd_init)

    d = sub.add_parser("diff", help="compare two JSON reports: what got fixed, what broke")
    d.add_argument("old", help="report from before the change (from run --json)")
    d.add_argument("new", help="report from after the change")
    d.set_defaults(func=cmd_diff)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "runs", None) is not None and not 1 <= args.runs <= 20:
        print("error: --runs must be from 1 to 20", file=sys.stderr)
        return EXIT_USAGE
    try:
        return args.func(args)
    except (SkillError, SpecError, AdapterError, ReportError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
