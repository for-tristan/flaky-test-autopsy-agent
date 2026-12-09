"""Stress-loop: run a single test repeatedly to surface race conditions.

The loop is the heart of the agent. A test that passes once may still hide a
race condition; running it ``stress_runs`` times with injected jitter forces
the race to manifest often enough to classify the test as flaky rather than
just unlucky.

Two implementations are provided:

* :class:`ShellStressLoop` -- delegates to ``scripts/stress_loop.sh``. This is
  the production path: the bash script is what runs inside the sandbox and is
  easy for a human to read and audit.
* :class:`PythonStressLoop` -- a pure-Python implementation used by unit
  tests and as a fallback when the shell script is not present.

Both produce the same :class:`agent.models.StressResult`.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from agent.config import AgentConfig
from agent.models import SingleRunResult, StressResult
from agent.sandbox import CommandResult, Sandbox

log = logging.getLogger("flaky.stress")


_STACKTRACE_RE = re.compile(
    r"(?:Traceback \(most recent call last\)|Error:|AssertionError|"
    r"Expected|Received|FAILED|✕|●)",
    re.IGNORECASE,
)


def _truncate(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return "...\n" + text[-limit:]


def _extract_stack_trace(log: str) -> str:
    """Best-effort extraction of the most relevant failure lines from a log."""
    lines = log.splitlines()
    matched: List[str] = []
    for i, line in enumerate(lines):
        if _STACKTRACE_RE.search(line):
            # grab the matched line plus a window of context below it
            window = lines[i : i + 12]
            matched.append("\n".join(window))
    if matched:
        return _truncate("\n---\n".join(matched))
    # fallback: last 25 lines
    return _truncate("\n".join(lines[-25:]))


class StressLoop:
    """Common interface for both shell and Python implementations."""

    def run(
        self,
        sandbox: Sandbox,
        repo_dir: Path,
        test_command: str,
        runs: int,
        cfg: AgentConfig,
    ) -> StressResult:  # pragma: no cover - implemented by subclasses
        raise NotImplementedError


class PythonStressLoop(StressLoop):
    """Pure-Python stress loop. Used in tests and as a fallback."""

    def run(
        self,
        sandbox: Sandbox,
        repo_dir: Path,
        test_command: str,
        runs: int,
        cfg: AgentConfig,
    ) -> StressResult:
        results: List[SingleRunResult] = []
        for i in range(runs):
            jitter = random.uniform(0, cfg.jitter_max_sec) if cfg.jitter_max_sec else 0.0
            if jitter:
                time.sleep(jitter)
            res: CommandResult = sandbox.run(
                test_command, cwd=repo_dir, timeout_sec=cfg.per_run_timeout_sec
            )
            results.append(
                SingleRunResult(
                    index=i,
                    exit_code=res.exit_code,
                    duration_sec=res.duration_sec,
                    log_excerpt=_truncate(res.combined),
                    timed_out=res.timed_out,
                )
            )
            log.info(
                "stress run %d/%d exit=%d duration=%.1fs %s",
                i + 1, runs, res.exit_code, res.duration_sec,
                "TIMEOUT" if res.timed_out else "",
            )
        return _aggregate(results)


class ShellStressLoop(StressLoop):
    """Production stress loop that delegates to ``scripts/stress_loop.sh``.

    The shell script runs the test N times, injects random sleep jitter, and
    prints a parseable summary line at the end. We capture its stdout and
    parse the per-run results out so the rest of the agent gets a structured
    :class:`StressResult`.
    """

    SUMMARY_RE = re.compile(r"Flakiness score:\s+(\d+)\s*/\s+(\d+)")
    RUN_LINE_RE = re.compile(r"Failure detected on run (\d+)")

    def __init__(self, script_path: Optional[Path] = None) -> None:
        self.script_path = script_path or Path(__file__).parent.parent / "scripts" / "stress_loop.sh"

    def run(
        self,
        sandbox: Sandbox,
        repo_dir: Path,
        test_command: str,
        runs: int,
        cfg: AgentConfig,
    ) -> StressResult:
        cmd = (
            f"bash {self.script_path} {runs} {cfg.jitter_max_sec} "
            f"{cfg.per_run_timeout_sec} -- {test_command}"
        )
        res = sandbox.run(cmd, cwd=repo_dir, timeout_sec=cfg.per_run_timeout_sec * runs + 120)
        return self._parse(res, runs)

    def _parse(self, res: CommandResult, runs: int) -> StressResult:
        text = res.combined
        summary = self.SUMMARY_RE.search(text)
        failures = int(summary.group(1)) if summary else (
            sum(1 for line in text.splitlines() if self.RUN_LINE_RE.search(line))
        )
        failed_indices = [
            int(self.RUN_LINE_RE.search(line).group(1))
            for line in text.splitlines()
            if self.RUN_LINE_RE.search(line)
        ]

        results: List[SingleRunResult] = []
        for i in range(runs):
            failed = (i + 1) in failed_indices
            results.append(
                SingleRunResult(
                    index=i,
                    exit_code=1 if failed else 0,
                    duration_sec=0.0,
                    log_excerpt=_truncate(text),
                )
            )
        return _aggregate(results, fallback_log=text)


def _aggregate(
    results: List[SingleRunResult],
    fallback_log: str = "",
) -> StressResult:
    failures = sum(1 for r in results if r.exit_code != 0)
    passes = len(results) - failures
    first_failure = next((r for r in results if r.exit_code != 0), None)
    first_log = first_failure.log_excerpt if first_failure else fallback_log
    stack = _extract_stack_trace(first_log)
    return StressResult(
        total=len(results),
        failures=failures,
        passes=passes,
        runs=results,
        first_failure_log=_truncate(first_log),
        representative_stack_trace=stack,
    )


def make_stress_loop(cfg: AgentConfig) -> StressLoop:
    """Pick the shell loop if its script exists; otherwise the Python loop."""
    script = Path(__file__).parent.parent / "scripts" / "stress_loop.sh"
    if script.exists() and not cfg.dry_run:
        return ShellStressLoop(script)
    return PythonStressLoop()
