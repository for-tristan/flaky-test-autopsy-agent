"""Tests for :mod:`agent.stress_loop` (pure-Python loop + shell parser)."""
from __future__ import annotations

from pathlib import Path

from agent.config import AgentConfig
from agent.models import SingleRunResult
from agent.sandbox import CommandResult, LocalSandbox
from agent.stress_loop import (
    PythonStressLoop,
    ShellStressLoop,
    _aggregate,
    _extract_stack_trace,
)


def test_aggregate_classifies_correctly():
    runs = [
        SingleRunResult(index=0, exit_code=0, duration_sec=0.1, log_excerpt="ok"),
        SingleRunResult(index=1, exit_code=1, duration_sec=0.1, log_excerpt="boom"),
        SingleRunResult(index=2, exit_code=0, duration_sec=0.1, log_excerpt="ok"),
    ]
    res = _aggregate(runs)
    assert res.total == 3
    assert res.failures == 1
    assert res.passes == 2
    assert res.verdict == "flaky"
    assert "boom" in res.first_failure_log


def test_aggregate_stable():
    runs = [SingleRunResult(index=i, exit_code=0, duration_sec=0.1, log_excerpt="ok")
            for i in range(10)]
    res = _aggregate(runs)
    assert res.verdict == "stable"
    assert res.failures == 0


def test_extract_stack_trace_finds_failure_lines():
    log = "some preamble\nTraceback (most recent call last):\n  File x\nAssertionError: bad\n"
    out = _extract_stack_trace(log)
    assert "Traceback" in out
    assert "AssertionError" in out


def test_extract_stack_trace_falls_back_to_tail():
    log = "line1\nline2\nline3\n"
    out = _extract_stack_trace(log)
    assert "line3" in out


def test_python_stress_loop_runs_against_local_sandbox(tmp_path):
    """End-to-end: run the Python stress loop on a trivial 'test' command."""
    cfg = AgentConfig(
        stress_runs=5, jitter_max_sec=0, per_run_timeout_sec=10,
        use_docker=False, workdir=tmp_path, dry_run=True,
    )
    sb = LocalSandbox(cfg)
    repo_dir = sb.clone_repo("file:///nonexistent", "HEAD")  # clone will fail; we override
    # We don't actually need a repo for this test; just run a command in the dir.
    # 'true' always exits 0, 'false' always exits 1 -- use 'true' for a stable result.
    repo_dir = tmp_path
    loop = PythonStressLoop()
    res = loop.run(sb, repo_dir, "true", runs=3, cfg=cfg)
    assert res.total == 3
    assert res.failures == 0
    assert res.verdict == "stable"
    sb.cleanup()


def test_shell_stress_loop_parser_handles_summary():
    """The shell parser extracts the flakiness score from a fake script output."""
    loop = ShellStressLoop(script_path=Path("/nonexistent/stress_loop.sh"))
    fake_output = (
        "Run 1/5...\nFailure detected on run 1\n"
        "Run 2/5...\nRun 3/5...\nFailure detected on run 3\n"
        "Run 4/5...\nRun 5/5...\n"
        "Flakiness score: 2 / 5 failures\n"
    )
    res = loop._parse(
        CommandResult(exit_code=2, stdout=fake_output, stderr="", duration_sec=1.0),
        runs=5,
    )
    assert res.total == 5
    assert res.failures == 2
    assert res.verdict == "flaky"


def test_shell_stress_loop_parser_handles_missing_summary():
    """When the summary line is absent, count 'Failure detected' lines."""
    loop = ShellStressLoop(script_path=Path("/nonexistent/stress_loop.sh"))
    fake_output = "Failure detected on run 1\nFailure detected on run 2\n"
    res = loop._parse(
        CommandResult(exit_code=2, stdout=fake_output, stderr="", duration_sec=1.0),
        runs=5,
    )
    assert res.failures == 2
