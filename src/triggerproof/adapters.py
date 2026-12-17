"""Agent adapters: run one prompt and report which skills the agent loaded.

Each adapter sets up an isolated workspace with the skills under test, sends
the prompt, and returns an Observation. Only Claude Code is supported today.
"""

from __future__ import annotations

import json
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
            cost = event.get("total_cost_usd")
            if isinstance(cost, (int, float)):
                obs.cost_usd = float(cost)
            if event.get("is_error"):
                obs.error = f"agent reported an error: {event.get('result') or event.get('subtype')}"
            return obs
    return obs


# Tools the agent may not use during a trigger test. The Skill tool stays
# available; everything that writes, runs commands or reaches the network is off.
DISALLOWED_TOOLS = "Bash Edit Write NotebookEdit WebFetch WebSearch Agent Read Glob Grep"


class ClaudeCodeAdapter:
    name = "claude-code"

    def __init__(self, model: Optional[str] = None, timeout: float = 120.0,
                 max_tool_calls: int = 6, binary: str = "claude"):
        self.model = model
        self.timeout = timeout
        self.max_tool_calls = max_tool_calls
        self.binary = binary

    def check_available(self) -> None:
        if shutil.which(self.binary) is None:
            raise AdapterError(
                f"'{self.binary}' was not found on PATH. Install Claude Code "
                "(npm install -g @anthropic-ai/claude-code) and sign in, or set ANTHROPIC_API_KEY."
            )

    def command(self, prompt: str) -> List[str]:
        cmd = [
            self.binary, "-p", prompt,
            "--output-format", "stream-json", "--verbose",
            "--setting-sources", "project",
            "--no-session-persistence",
            "--disallowedTools", DISALLOWED_TOOLS,
        ]
        if self.model:
            cmd += ["--model", self.model]
        return cmd

    def run(self, prompt: str, skills: Sequence[Skill]) -> Observation:
        with tempfile.TemporaryDirectory(prefix="triggerproof-") as tmp:
            target = Path(tmp) / ".claude" / "skills"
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
                    obs = parse_stream(proc.stdout, self.max_tool_calls, on_stop=stop)
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                finally:
                    watchdog.cancel()
                    if proc.stdout is not None:
                        proc.stdout.close()

                if state["timed_out"] and not obs.skills_invoked:
                    return Observation(error=f"timed out after {self.timeout:.0f}s",
                                       skills_loaded=obs.skills_loaded)
                if not state["stopped_early"] and proc.returncode not in (0, None) \
                        and obs.error is None and not obs.skills_invoked:
                    stderr.seek(0)
                    err = stderr.read().strip().splitlines()
                    tail = err[-1] if err else f"exit code {proc.returncode}"
                    obs.error = f"{self.binary} failed: {tail}"
                return obs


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


ADAPTERS = {"claude-code": ClaudeCodeAdapter}
