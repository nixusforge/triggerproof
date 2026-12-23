"""Tests for triggerproof. Run from the repo root:

    python3 -m unittest discover -s tests -v

No network or agent calls: the Claude Code adapter is exercised against a fake
`claude` executable, and the stream parser against events recorded from a real
Claude Code run (tests/fixtures/claude_skill_fired.jsonl).
"""

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from triggerproof import cli  # noqa: E402
from triggerproof.diff import (FIXED, REGRESSED, ReportError, compare, diff_report,  # noqa: E402
                               has_regressions, load_report, skipped_skills)
from triggerproof.adapters import (AntigravityAdapter, ClaudeCodeAdapter, CodexAdapter, Observation,  # noqa: E402
                                   ScriptedAdapter, parse_antigravity, parse_codex, parse_stream)  # noqa: E402
from triggerproof.report import json_report, markdown_report, text_report  # noqa: E402
from triggerproof.runner import SHOULD, SHOULD_NOT, run_skill  # noqa: E402
from triggerproof.skill import (SkillError, check_overlaps, check_skill, discover,  # noqa: E402
                                load_skill, overlap, parse_frontmatter)
from triggerproof.spec import SpecError, TriggerSpec, parse_spec  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "claude_skill_fired.jsonl"

GOOD_DESC = ("Run an active-recall study session over a flashcard deck. "
             "Use when the user wants to study or says quiz me.")


def make_skill(root: Path, name: str, description: str = GOOD_DESC, dir_name: str = None,
               triggers: str = None) -> Path:
    d = root / (dir_name or name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n",
                                encoding="utf-8")
    if triggers is not None:
        (d / "triggers.toml").write_text(textwrap.dedent(triggers), encoding="utf-8")
    return d


class FrontmatterTests(unittest.TestCase):
    def test_plain_and_quoted_values(self):
        f = parse_frontmatter('---\nname: pdf\ndescription: "Handles PDFs: forms, merges."\n---\nbody')
        self.assertEqual(f["name"], "pdf")
        self.assertEqual(f["description"], "Handles PDFs: forms, merges.")

    def test_single_quotes_unescape(self):
        f = parse_frontmatter("---\nname: x\ndescription: 'It''s fine'\n---\n")
        self.assertEqual(f["description"], "It's fine")

    def test_folded_and_literal_blocks(self):
        f = parse_frontmatter("---\nname: x\ndescription: >\n  line one\n  line two\nnotes: |\n  a\n  b\n---\n")
        self.assertEqual(f["description"], "line one line two")
        self.assertEqual(f["notes"], "a\nb")

    def test_plain_scalar_spanning_lines(self):
        f = parse_frontmatter("---\nname: x\ndescription: first part\n  second part\n---\n")
        self.assertEqual(f["description"], "first part second part")

    def test_nested_metadata_is_skipped_without_breaking_later_keys(self):
        f = parse_frontmatter("---\nname: x\nmetadata:\n  author: me\n  version: \"1\"\ndescription: d\n---\n")
        self.assertEqual(f["metadata"], "")
        self.assertEqual(f["description"], "d")
        self.assertNotIn("author", f)

    def test_missing_delimiters(self):
        with self.assertRaises(SkillError):
            parse_frontmatter("name: x\n")
        with self.assertRaises(SkillError):
            parse_frontmatter("---\nname: x\n")


class StaticCheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def findings(self, name, description=GOOD_DESC, dir_name=None):
        return check_skill(load_skill(make_skill(self.root, name, description, dir_name)))

    def test_valid_skill_has_no_findings(self):
        self.assertEqual(self.findings("study-session"), [])

    def test_invalid_names(self):
        for bad in ("Study", "-study", "study-", "stu--dy", "study_session", "a" * 65):
            with self.subTest(name=bad):
                errors = [f for f in self.findings(bad, dir_name=f"d{abs(hash(bad))}") if f.level == "error"]
                self.assertTrue(errors)

    def test_name_must_match_folder(self):
        msgs = [f.message for f in self.findings("study-session", dir_name="other")]
        self.assertTrue(any("folder name" in m for m in msgs))

    def test_description_rules(self):
        self.assertTrue(any(f.level == "error" for f in self.findings("long", "x " * 600)))
        short = self.findings("short", "Helps with PDFs.")
        self.assertTrue(any("very short" in f.message for f in short))
        self.assertTrue(any("when to use" in f.message for f in short))
        missing = check_skill(load_skill(self._raw("nodesc", "---\nname: nodesc\n---\n")))
        self.assertTrue(any("missing required 'description'" in f.message for f in missing))

    def _raw(self, name, text):
        d = self.root / name
        d.mkdir()
        (d / "SKILL.md").write_text(text, encoding="utf-8")
        return d

    def test_overlap_warning(self):
        a = load_skill(make_skill(self.root, "quiz-a", "Quiz the user on flashcards and spaced repetition decks. Use when studying."))
        b = load_skill(make_skill(self.root, "quiz-b", "Quiz the user on flashcards in spaced repetition decks. Use when reviewing."))
        c = load_skill(make_skill(self.root, "pdf", "Extract tables from PDF files and fill forms. Use when handling PDFs."))
        self.assertGreater(overlap(a.description, b.description), 0.5)
        warnings = check_overlaps([a, b, c])
        self.assertEqual(len(warnings), 1)
        self.assertIn("quiz-b", warnings[0].message)

    def test_discover_finds_nested_skills_and_skips_hidden(self):
        make_skill(self.root / "skills", "one")
        make_skill(self.root / "skills" / "group", "two")
        make_skill(self.root / ".hidden", "three")
        names = sorted(p.name for p in discover(self.root))
        self.assertEqual(names, ["one", "two"])
        self.assertEqual(discover(self.root / "skills" / "one"), [(self.root / "skills" / "one").resolve()])


class SpecTests(unittest.TestCase):
    def test_defaults(self):
        spec = parse_spec({"should_trigger": ["quiz me"]})
        self.assertEqual((spec.runs, spec.min_trigger_rate, spec.max_false_rate), (3, 0.8, 0.2))

    def test_rejects_bad_values(self):
        bad = [
            {},
            {"should_trigger": "quiz me"},
            {"should_trigger": ["quiz me", "quiz me"]},
            {"should_trigger": ["a"], "should_not_trigger": ["a"]},
            {"should_trigger": ["a"], "runs": 0},
            {"should_trigger": ["a"], "runs": 21},
            {"should_trigger": ["a"], "runs": True},
            {"should_trigger": ["a"], "min_trigger_rate": 1.5},
            {"should_trigger": ["a"], "colour": "red"},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(SpecError):
                parse_spec(data)


class StreamParserTests(unittest.TestCase):
    def test_real_claude_code_events_detect_the_skill_and_stop_early(self):
        stopped = []
        lines = FIXTURE.read_text(encoding="utf-8").splitlines()
        obs = parse_stream(lines, on_stop=lambda: stopped.append(True))
        self.assertEqual(obs.skills_invoked, ["study-session"])
        self.assertIn("study-session", obs.skills_loaded)
        self.assertEqual(obs.tool_calls, 1)
        self.assertEqual(stopped, [True])

    def _events(self, *tool_names, result=True):
        out = [json.dumps({"type": "system", "subtype": "init", "skills": ["a", "b"]})]
        for name in tool_names:
            block = {"type": "tool_use", "name": name, "input": {"skill": "plugin:b"} if name == "Skill" else {}}
            out.append(json.dumps({"type": "assistant", "message": {"content": [block]}}))
        if result:
            out.append(json.dumps({"type": "result", "subtype": "success", "total_cost_usd": 0.01}))
        return out

    def test_no_skill_reads_cost_from_result(self):
        obs = parse_stream(["not json", ""] + self._events())
        self.assertEqual(obs.skills_invoked, [])
        self.assertEqual(obs.cost_usd, 0.01)
        self.assertEqual(obs.skills_loaded, ["a", "b"])

    def test_namespaced_skill_is_normalized(self):
        self.assertEqual(parse_stream(self._events("Skill")).skills_invoked, ["b"])

    def test_stops_after_max_tool_calls(self):
        obs = parse_stream(self._events("Glob", "Read", "Grep", "Skill"), max_tool_calls=2)
        self.assertEqual(obs.tool_calls, 2)
        self.assertEqual(obs.skills_invoked, [])

    def test_error_result(self):
        line = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True})
        self.assertIn("error", parse_stream([line]).error)


def obs(*fired, loaded=("target", "other"), error=None):
    return Observation(skills_invoked=list(fired), skills_loaded=list(loaded), error=error, cost_usd=0.001)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.target = load_skill(make_skill(Path(self._tmp.name), "target"))

    def tearDown(self):
        self._tmp.cleanup()

    def run_case(self, script, spec):
        return run_skill(self.target, [self.target], spec, ScriptedAdapter(script))

    def test_rates_and_pass_fail(self):
        spec = TriggerSpec(should_trigger=["yes"], should_not_trigger=["no"], runs=5)
        script = {
            "yes": [obs("target"), obs("target"), obs("target"), obs("target"), obs()],  # 4/5 = 0.8 passes
            "no": [obs(), obs(), obs("target"), obs(), obs()],  # 1/5 = 0.2 passes
        }
        r = self.run_case(script, spec)
        self.assertTrue(r.passed)
        self.assertEqual([p.rate for p in r.prompts], [0.8, 0.2])
        self.assertAlmostEqual(r.cost_usd, 0.01)

    def test_below_threshold_fails_and_collisions_are_counted(self):
        spec = TriggerSpec(should_trigger=["yes"], runs=3)
        r = self.run_case({"yes": [obs("target"), obs("other"), obs("other")]}, spec)
        self.assertFalse(r.passed)
        self.assertEqual(r.prompts[0].others["other"], 2)

    def test_errors_are_excluded_from_the_rate(self):
        spec = TriggerSpec(should_trigger=["yes"], runs=3)
        r = self.run_case({"yes": [obs("target"), obs(error="boom"), obs("target")]}, spec)
        p = r.prompts[0]
        self.assertEqual((p.completed, p.rate, p.passed), (2, 1.0, True))

    def test_all_errors_fail(self):
        spec = TriggerSpec(should_trigger=["yes"], runs=2)
        r = self.run_case({"yes": [obs(error="x"), obs(error="y")]}, spec)
        self.assertFalse(r.passed)
        self.assertIsNone(r.prompts[0].rate)

    def test_skill_not_loaded_fails_even_should_not_trigger(self):
        spec = TriggerSpec(should_not_trigger=["no"], runs=1)
        r = self.run_case({"no": [obs(loaded=("something-else",))]}, spec)
        self.assertFalse(r.passed)
        self.assertTrue(r.prompts[0].not_loaded)
        self.assertIn("did not load", text_report([r]))

    def test_reports(self):
        spec = TriggerSpec(should_trigger=["a | b"], runs=1)
        r = self.run_case({"a | b": [obs("target")]}, spec)
        self.assertIn("a \\| b", markdown_report([r]))
        data = json.loads(json_report([r]))
        self.assertEqual(data["summary"]["prompts_passed"], 1)
        self.assertEqual(data["skills"][0]["prompts"][0]["expect"], "trigger")
        self.assertEqual(r.prompts[0].kind, SHOULD)
        self.assertNotEqual(SHOULD, SHOULD_NOT)


FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
mode = os.environ.get("FAKE_MODE", "keyword")
if mode == "hang":
    time.sleep(30)
if mode == "fail":
    print("auth failed: not signed in", file=sys.stderr)
    sys.exit(1)
skills = sorted(os.listdir(".claude/skills"))
print(json.dumps({"type": "system", "subtype": "init", "skills": skills}), flush=True)
if "quiz" in prompt.lower():
    block = {"type": "tool_use", "name": "Skill", "input": {"skill": "study-session"}}
    print(json.dumps({"type": "assistant", "message": {"content": [block]}}), flush=True)
    time.sleep(30)  # a real agent keeps going; triggerproof must stop it
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}}))
print(json.dumps({"type": "result", "subtype": "success", "total_cost_usd": 0.002}), flush=True)
if os.environ.get("FAKE_MODE") == "slow-exit":
    time.sleep(30)
'''


class ClaudeAdapterTests(unittest.TestCase):
    """Runs the real subprocess code path against a fake `claude` script."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.bin = tmp / "bin"
        self.bin.mkdir()
        fake = self.bin / "claude"
        fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.skill_dir = make_skill(tmp / "skills", "study-session", triggers="""
            runs = 2
            should_trigger = ["Quiz me on my cards"]
            should_not_trigger = ["Write a haiku about autumn"]
        """)
        self.skill = load_skill(self.skill_dir)
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{self.old_path}"

    def tearDown(self):
        os.environ["PATH"] = self.old_path
        os.environ.pop("FAKE_MODE", None)
        self._tmp.cleanup()

    def test_fires_and_stops_the_agent_early(self):
        import time
        start = time.monotonic()
        o = ClaudeCodeAdapter(timeout=20).run("Quiz me please", [self.skill])
        self.assertEqual(o.skills_invoked, ["study-session"])
        self.assertEqual(o.skills_loaded, ["study-session"])
        self.assertLess(time.monotonic() - start, 10, "should not wait for the agent to finish")

    def test_quiet_run_reports_cost(self):
        o = ClaudeCodeAdapter(timeout=20).run("Write a haiku", [self.skill])
        self.assertEqual(o.skills_invoked, [])
        self.assertEqual(o.cost_usd, 0.002)
        self.assertIsNone(o.error)

    def test_timeout(self):
        os.environ["FAKE_MODE"] = "hang"
        o = ClaudeCodeAdapter(timeout=1).run("anything", [self.skill])
        self.assertIn("timed out", o.error)

    def test_slow_exit_after_the_result_is_not_an_error(self):
        os.environ["FAKE_MODE"] = "slow-exit"
        o = ClaudeCodeAdapter(timeout=20, exit_grace=0.5).run("Write a haiku", [self.skill])
        self.assertIsNone(o.error)
        self.assertEqual(o.skills_invoked, [])

    def test_connected_apps_are_left_out(self):
        self.assertIn("--strict-mcp-config", ClaudeCodeAdapter().command("hi"))

    def test_failure_surfaces_stderr(self):
        os.environ["FAKE_MODE"] = "fail"
        o = ClaudeCodeAdapter(timeout=20).run("anything", [self.skill])
        self.assertIn("auth failed", o.error)

    def test_cli_run_end_to_end(self):
        report = Path(self._tmp.name) / "report.json"
        summary = Path(self._tmp.name) / "summary.md"
        code, out, err = run_cli("run", str(self.skill_dir.parent), "--json", str(report),
                                 "--markdown", str(summary), "--timeout", "20")
        self.assertEqual(code, 0, out + err)
        self.assertIn("PASS  study-session", out)
        self.assertIn("2/2", out)
        data = json.loads(report.read_text())
        self.assertEqual(data["summary"]["prompts_passed"], 2)
        self.assertIn("✅", summary.read_text())


class OtherAgentTests(unittest.TestCase):
    """Codex and Antigravity load a skill by opening its SKILL.md."""

    def codex(self, *commands, end="turn.completed", **extra):
        ev = [{"type": "item.started", "item": {"type": "command_execution", "command": c}} for c in commands]
        return [json.dumps(e) for e in ev + [{"type": end, **extra}]]

    def agy(self, *params, error=""):
        ev = [{"event": "step_update", "step_update": {"step_type": "tool", "state": "ACTIVE",
                                                       "tool_info": {"parameters": p}}} for p in params]
        return [json.dumps(e) for e in ev + [{"event": "result", "result": {"error": error}}]]

    def test_codex_opens_a_skill(self):
        stopped = []
        o = parse_codex(self.codex("ls", "bash -lc 'sed -n 1,200p /x/.agents/skills/undo/SKILL.md'"),
                        on_stop=lambda: stopped.append(1))
        self.assertEqual((o.skills_invoked, stopped), (["undo"], [1]))

    def test_looking_at_every_skill_is_not_a_choice(self):
        o = parse_codex(self.codex("cat skills/undo/SKILL.md skills/prove-it/SKILL.md", "cat skills/*/SKILL.md"))
        self.assertEqual(o.skills_invoked, [])
        self.assertTrue(o.finished)

    def test_codex_error(self):
        o = parse_codex(self.codex(end="turn.failed", error={"message": "usage limit"}))
        self.assertIn("usage limit", o.error)

    def test_antigravity_opens_a_skill(self):
        o = parse_antigravity(self.agy({"CommandLine": "ls"}, {"Path": "/x/.agents/skills/undo/SKILL.md"}))
        self.assertEqual(o.skills_invoked, ["undo"])

    def test_antigravity_quiet_and_error(self):
        self.assertEqual(parse_antigravity(self.agy({"Path": "/x/notes.md"})).skills_invoked, [])
        self.assertIn("timed out", parse_antigravity(self.agy(error="timed out")).error)

    def test_both_run_read_only_on_the_shared_skills_folder(self):
        self.assertIn("read-only", CodexAdapter().command("hi"))
        self.assertIn("--sandbox", AntigravityAdapter().command("hi"))
        self.assertEqual({CodexAdapter.skills_dir, AntigravityAdapter.skills_dir}, {".agents/skills"})


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_check_passes_with_warning_for_missing_tests(self):
        make_skill(self.root, "study-session")
        code, out, _ = run_cli("check", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("no triggers.toml", out)

    def test_check_fails_on_spec_error(self):
        make_skill(self.root, "bad-name", dir_name="other")
        code, out, _ = run_cli("check", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("folder name", out)

    def test_check_reports_invalid_triggers_file(self):
        make_skill(self.root, "study-session", triggers="runs = 0\nshould_trigger = ['x']\n")
        code, out, _ = run_cli("check", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("runs", out)

    def test_init_writes_template_and_refuses_overwrite(self):
        d = make_skill(self.root, "study-session")
        self.assertEqual(run_cli("init", str(d))[0], 0)
        self.assertIn("should_trigger", (d / "triggers.toml").read_text())
        self.assertEqual(run_cli("init", str(d))[0], 2)

    def test_run_without_tests_is_a_usage_error(self):
        make_skill(self.root, "study-session")
        code, _, err = run_cli("run", str(self.root))
        self.assertEqual(code, 2)
        self.assertIn("triggerproof init", err)

    def test_missing_path_and_bad_runs(self):
        self.assertEqual(run_cli("check", str(self.root / "nope"))[0], 2)
        self.assertEqual(run_cli("run", str(self.root), "--runs", "50")[0], 2)


    def test_help_lists_every_command(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            cli.main(["--help"])
        for command in ("check", "run", "init", "diff"):
            self.assertIn(command, out.getvalue())

    def test_init_on_a_folder_without_skill_md_is_a_usage_error(self):
        self.assertEqual(run_cli("init", str(self.root))[0], 2)
        self.assertFalse((self.root / "triggers.toml").exists())

    def test_check_finds_collisions_across_skills(self):
        make_skill(self.root, "quiz-a", "Quiz the user on flashcards. Use when the user says quiz me on my flashcards.")
        make_skill(self.root, "quiz-b", "Quiz the user on flashcards. Use when the user says quiz me on my flashcards.")
        code, out, _ = run_cli("check", str(self.root))
        self.assertEqual(code, 0)  # overlap is a warning, not an error
        self.assertIn("description overlaps 100% with 'quiz-b'", out)


FIXTURES = ROOT / "tests" / "fixtures"


def report_for(target, script, spec, path: Path) -> Path:
    r = run_skill(target, [target], spec, ScriptedAdapter(script))
    path.write_text(json_report([r]), encoding="utf-8")
    return path


class DiffTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.target = load_skill(make_skill(self.root, "target"))

    def tearDown(self):
        self._tmp.cleanup()

    def test_real_reports_show_the_fixes_and_no_regressions(self):
        """Round 0 vs round 2 of tuning build-curriculum, recorded from real Claude Code runs."""
        old, new = load_report(FIXTURES / "report_round0.json"), load_report(FIXTURES / "report_round2.json")
        changes = compare(old, new)
        self.assertEqual(sum(c.status == FIXED for c in changes), 3)
        self.assertFalse(has_regressions(changes))
        self.assertEqual(skipped_skills(old, new), ["study-session"])
        self.assertIn("study-session: only in one report", diff_report(changes, skipped_skills(old, new)))

    def test_real_reports_catch_a_regression(self):
        """Round 1 of tuning write-trigger-tests fixed two prompts and broke one."""
        changes = compare(load_report(FIXTURES / "report_self_round0.json"),
                          load_report(FIXTURES / "report_self_round1.json"))
        broke = [c for c in changes if c.status == REGRESSED]
        self.assertEqual(len(broke), 1)
        self.assertIn("SKILL.md", broke[0].prompt)
        self.assertEqual((broke[0].old_rate, broke[0].new_rate), ("2/2", "0/3"))
        code, out, _ = run_cli("diff", str(FIXTURES / "report_self_round0.json"),
                               str(FIXTURES / "report_self_round1.json"))
        self.assertEqual(code, 1)
        self.assertIn("1 regressed", out)

    def test_added_removed_and_error_runs(self):
        old = report_for(self.target, {"a": [obs("target")] * 2, "b": [obs("target")] * 2},
                         TriggerSpec(should_trigger=["a", "b"], runs=2), self.root / "old.json")
        new = report_for(self.target, {"a": [obs("target"), obs(error="x")], "c": [obs(), obs()]},
                         TriggerSpec(should_trigger=["a", "c"], runs=2), self.root / "new.json")
        changes = {c.prompt: c for c in compare(load_report(old), load_report(new))}
        self.assertEqual(changes["a"].new_rate, "1/1")  # the errored run is left out of the rate
        self.assertEqual(changes["b"].status, "removed")
        self.assertEqual(changes["c"].status, "new")
        self.assertFalse(changes["c"].new_passed)
        code, out, _ = run_cli("diff", str(old), str(new))
        self.assertEqual(code, 0)
        self.assertIn("new, FAILING", out)

    def test_whitespace_changes_in_a_prompt_still_match(self):
        a = report_for(self.target, {"quiz  me\nnow": [obs("target")]},
                       TriggerSpec(should_trigger=["quiz  me\nnow"], runs=1), self.root / "a.json")
        b = report_for(self.target, {"quiz me now": [obs()]},
                       TriggerSpec(should_trigger=["quiz me now"], runs=1), self.root / "b.json")
        changes = compare(load_report(a), load_report(b))
        self.assertEqual([c.status for c in changes], [REGRESSED])

    def test_bad_input_is_a_usage_error(self):
        junk = self.root / "junk.json"
        junk.write_text("not json", encoding="utf-8")
        wrong = self.root / "wrong.json"
        wrong.write_text('{"hello": 1}', encoding="utf-8")
        with self.assertRaises(ReportError):
            load_report(wrong)
        for args in ((junk, junk), (wrong, wrong), (self.root / "missing.json", junk)):
            code, _, err = run_cli("diff", *map(str, args))
            self.assertEqual(code, 2, err)
            self.assertIn("error:", err)


if __name__ == "__main__":
    unittest.main()
