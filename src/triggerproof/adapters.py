"""Agent adapters: run one prompt and report which skills the agent loaded.

Each adapter sets up an isolated workspace with the skills under test, sends
the prompt, and returns an Observation. Claude Code, Codex CLI and Antigravity
CLI are supported.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from .skill import Skill


@dataclass
class Observation:
    skills_invoked: List[str] = field(default_factory=list)
    skills_loaded: Optional[List[str]] = None  # what the agent listed at startup, if known
    tool_calls: int = 0
    error: Optional[str] = None
    cost_usd: Optional[float] = None
    finished: bool = False  # the agent sent its final result

    def fired(self, name: str) -> bool:
        return name in self.skills_invoked


class AdapterError(Exception):
    """Raised when an agent cannot be started at all."""


def _normalize(skill_ref: str) -> str:
    # Plugin skills can be namespaced as "plugin:skill".
    return skill_ref.rsplit(":", 1)[-1].strip()


def parse_stream(lines: Iterable[str], max_tool_calls: int = 6,
                 on_stop: Optional[Callable[[], None]] = None) -> Observation:
    """Read Claude Code stream-json events until a skill fires or a limit is hit.

    Stops at the first Skill tool call (the question has been answered), after
    max_tool_calls other tool calls, or at the final result event.
    """
    obs = Observation()
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            skills = event.get("skills")
            if isinstance(skills, list):
                obs.skills_loaded = [_normalize(str(s)) for s in skills]
        elif kind == "assistant":
            for block in event.get("message", {}).get("content", []) or []:
                if block.get("type") != "tool_use":
                    continue
                obs.tool_calls += 1
                if block.get("name") == "Skill":
                    ref = (block.get("input") or {}).get("skill")
                    if isinstance(ref, str) and ref:
                        obs.skills_invoked.append(_normalize(ref))
                        if on_stop:
                            on_stop()
                        return obs
                if obs.tool_calls >= max_tool_calls:
                    if on_stop:
                        on_stop()
                    return obs
        elif kind == "result":
            obs.finished = True
            cost = event.get("total_cost_usd")
            if isinstance(cost, (int, float)):
                obs.cost_usd = float(cost)
            if event.get("is_error"):
                obs.error = f"agent reported an error: {event.get('result') or event.get('subtype')}"
            return obs
    return obs


_SKILL_FILE = re.compile(r"([A-Za-z0-9._-]+)[/\\\\]+SKILL\.md")


def _opened_skill(text: object) -> Optional[str]:
    """The skill whose SKILL.md a command or path opens, if it is exactly one.

    A listing such as `cat skills/*/SKILL.md` or a command that names several
    skills is the agent looking around, not choosing.
    """
    names = set(_SKILL_FILE.findall(text)) if isinstance(text, str) else set()
    return names.pop() if len(names) == 1 else None


def _watch(obs: Observation, text: object, max_tool_calls: int,
           on_stop: Optional[Callable[[], None]]) -> bool:
    """Count one tool call. True when the run has answered the question."""
    obs.tool_calls += 1
    name = _opened_skill(text)
    if name:
        obs.skills_invoked.append(name)
    if name or obs.tool_calls >= max_tool_calls:
        if on_stop:
            on_stop()
        return True
    return False


def _events(lines: Iterable[str]) -> Iterable[dict]:
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def parse_codex(lines: Iterable[str], max_tool_calls: int = 6,
                on_stop: Optional[Callable[[], None]] = None) -> Observation:
    """Read `codex exec --json` events. Codex loads a skill by opening its SKILL.md."""
    obs = Observation()
    for event in _events(lines):
        kind = event.get("type")
        item = event.get("item") or {}
        if kind == "item.started" and item.get("type") == "command_execution":
            if _watch(obs, item.get("command"), max_tool_calls, on_stop):
                return obs
        elif kind == "turn.failed":
            obs.error = f"agent reported an error: {(event.get('error') or {}).get('message')}"
            return obs
        elif kind == "turn.completed":
            obs.finished = True
            return obs
    return obs


def parse_antigravity(lines: Iterable[str], max_tool_calls: int = 6,
                      on_stop: Optional[Callable[[], None]] = None) -> Observation:
    """Read `agy -p --output-format stream-json` events. A skill loads when its SKILL.md is read."""
    obs = Observation()
    for event in _events(lines):
        step = event.get("step_update") or {}
        if step.get("step_type") == "tool" and step.get("state") == "ACTIVE":
            args = (step.get("tool_info") or {}).get("parameters") or {}
            if _watch(obs, args.get("Path") or args.get("CommandLine"), max_tool_calls, on_stop):
                return obs
        elif event.get("event") == "result":
            result = event.get("result") or {}
            obs.finished = True
            if result.get("error"):
                obs.error = f"agent reported an error: {result['error']}"
            return obs
    return obs


# Tools the agent may not use during a trigger test. The Skill tool stays
# available; everything that writes, runs commands or reaches the network is off.
DISALLOWED_TOOLS = "Bash Edit Write NotebookEdit WebFetch WebSearch Agent Read Glob Grep"


class CliAdapter:
    """Runs a command-line agent in a throwaway folder that holds only the skills."""

    name = ""
    default_binary = ""
    skills_dir = ".agents/skills"
    install_hint = ""
    parse = staticmethod(parse_stream)

    def __init__(self, model: Optional[str] = None, timeout: float = 120.0,
                 max_tool_calls: int = 6, binary: Optional[str] = None,
                 exit_grace: float = 10.0):
        self.model = model
        self.timeout = timeout
        self.max_tool_calls = max_tool_calls
        self.binary = binary or self.default_binary
        self.exit_grace = exit_grace  # seconds to let the agent close by itself

    def check_available(self) -> None:
        if shutil.which(self.binary) is None:
            raise AdapterError(f"'{self.binary}' was not found on PATH. {self.install_hint}")

    def command(self, prompt: str) -> List[str]:
        raise NotImplementedError

    def run(self, prompt: str, skills: Sequence[Skill]) -> Observation:
        with tempfile.TemporaryDirectory(prefix="triggerproof-") as tmp:
            target = Path(tmp) / self.skills_dir
            target.mkdir(parents=True)
            for skill in skills:
                shutil.copytree(skill.path, target / skill.name, dirs_exist_ok=True)
            stderr_path = Path(tmp) / "stderr.txt"
            with stderr_path.open("w+", encoding="utf-8") as stderr:
                try:
                    proc = subprocess.Popen(
                        self.command(prompt), cwd=tmp, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=stderr, text=True,
                    )
                except OSError as exc:
                    return Observation(error=f"could not start {self.binary}: {exc}")

                state = {"stopped_early": False, "timed_out": False}

                def stop() -> None:
                    state["stopped_early"] = True
                    proc.terminate()

                def on_timeout() -> None:
                    state["timed_out"] = True
                    proc.kill()

                # A watchdog, so a silent or hung agent cannot block the run.
                watchdog = threading.Timer(self.timeout, on_timeout)
                watchdog.start()
                try:
                    assert proc.stdout is not None
                    obs = self.parse(proc.stdout, self.max_tool_calls, on_stop=stop)
                    try:
                        proc.wait(timeout=self.exit_grace)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                finally:
                    watchdog.cancel()
                    if proc.stdout is not None:
                        proc.stdout.close()

                if state["timed_out"] and not obs.skills_invoked and not obs.finished:
                    return Observation(error=f"timed out after {self.timeout:.0f}s",
                                       skills_loaded=obs.skills_loaded)
                if not state["stopped_early"] and not obs.finished and proc.returncode not in (0, None) \
                        and obs.error is None and not obs.skills_invoked:
                    stderr.seek(0)
                    err = stderr.read().strip().splitlines()
                    tail = err[-1] if err else f"exit code {proc.returncode}"
                    obs.error = f"{self.binary} failed: {tail}"
                return obs


class ClaudeCodeAdapter(CliAdapter):
    name = "claude-code"
    default_binary = "claude"
    skills_dir = ".claude/skills"
    install_hint = ("Install Claude Code (npm install -g @anthropic-ai/claude-code) and sign in, "
                    "or set ANTHROPIC_API_KEY.")

    def command(self, prompt: str) -> List[str]:
        cmd = [
            self.binary, "-p", prompt,
            "--output-format", "stream-json", "--verbose",
            "--setting-sources", "project",
            "--strict-mcp-config",  # leave the user's connected apps out of the test
            "--no-session-persistence",
            "--disallowedTools", DISALLOWED_TOOLS,
        ]
        if self.model:
            cmd += ["--model", self.model]
        return cmd


class CodexAdapter(CliAdapter):
    name = "codex"
    default_binary = "codex"
    install_hint = "Install Codex CLI (npm install -g @openai/codex) and sign in."
    parse = staticmethod(parse_codex)

    def command(self, prompt: str) -> List[str]:
        cmd = [self.binary, "exec", "--json", "--ephemeral", "--skip-git-repo-check",
               "--sandbox", "read-only"]
        return cmd + (["-m", self.model] if self.model else []) + ["--", prompt]


class AntigravityAdapter(CliAdapter):
    name = "antigravity"
    default_binary = "agy"
    install_hint = "Install Antigravity CLI and sign in."
    parse = staticmethod(parse_antigravity)

    def command(self, prompt: str) -> List[str]:
        cmd = [self.binary, "-p", prompt, "--output-format", "stream-json", "--sandbox"]
        return cmd + (["--model", self.model] if self.model else [])


class ScriptedAdapter:
    """Test double: returns pre-set observations keyed by prompt."""

    name = "scripted"

    def __init__(self, script: Dict[str, List[Observation]]):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: List[str] = []

    def check_available(self) -> None:
        return None

    def run(self, prompt: str, skills: Sequence[Skill]) -> Observation:
        self.calls.append(prompt)
        queue = self.script.get(prompt)
        if not queue:
            return Observation(error="no scripted observation")
        return queue.pop(0)


ADAPTERS = {a.name: a for a in (ClaudeCodeAdapter, CodexAdapter, AntigravityAdapter)}
