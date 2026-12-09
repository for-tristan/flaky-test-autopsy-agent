"""End-to-end orchestrator test with all side-effecting seams faked.

This is the single most important test: it proves the full pipeline
(clone -> stress -> classify -> autopsy -> patch -> verify -> PR-target)
wires together correctly without needing Docker, an LLM, or GitHub.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import List

import pytest

from agent.config import AgentConfig
from agent.llm_patch import LLMClient
from agent.models import (
    FailedTest,
    FailureContext,
    GitAutopsyReport,
    SingleRunResult,
    StressResult,
)
from agent.orchestrator import run_autopsy
from agent.sandbox import CommandResult, LocalSandbox, Sandbox
from agent.stress_loop import StressLoop


class FakeSandbox(LocalSandbox):
    """A LocalSandbox that skips the real git clone and uses a pre-built repo."""

    def __init__(self, cfg: AgentConfig, repo_dir: Path) -> None:
        super().__init__(cfg)
        self._fake_repo = repo_dir

    def clone_repo(self, repo_url: str, commit_sha: str) -> Path:
        return self._fake_repo


class ScriptedStressLoop(StressLoop):
    """Returns a scripted sequence of StressResults (one per call)."""

    def __init__(self, results: List[StressResult]) -> None:
        self.results = list(results)
        self.calls = 0

    def run(self, sandbox, repo_dir, test_command, runs, cfg) -> StressResult:
        result = self.results[self.calls]
        self.calls += 1
        return result


class FakeLLM(LLMClient):
    """Returns a no-op patch so the pipeline's apply/verify path is exercised."""

    def __init__(self, patch_diff: str = "") -> None:
        self.patch_diff = patch_diff
        self.calls = 0

    def complete(self, system, user, cfg) -> str:
        self.calls += 1
        import json
        return json.dumps({
            "root_cause": "stub root cause",
            "explanation": "stub explanation",
            "affected_files": [],
            "confidence": "low",
            "patch_diff": self.patch_diff,
        })


def _stress(failures: int, total: int = 50) -> StressResult:
    runs = [
        SingleRunResult(index=i, exit_code=1 if i < failures else 0,
                        duration_sec=0.1, log_excerpt="Traceback\nAssertionError")
        for i in range(total)
    ]
    return StressResult(
        total=total, failures=failures, passes=total - failures, runs=runs,
        first_failure_log="tb", representative_stack_trace="AssertionError",
    )


def _init_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo_dir)], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "t@t"], check=True)
    f = repo_dir / "tests" / "test_x.py"
    f.parent.mkdir(parents=True)
    f.write_text("def test_x(): assert 1\n")
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], check=True)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "init"], check=True, env=env)


@pytest.mark.asyncio
async def test_orchestrator_classifies_stable_and_skips_autopsy(tmp_path):
    cfg = AgentConfig(use_docker=False, workdir=tmp_path, dry_run=True,
                     stress_runs=10, verify_runs=10, open_pr=False)
    _init_repo(tmp_path / "repo")
    sb = FakeSandbox(cfg, tmp_path / "repo")
    # 0 failures -> stable -> no LLM call.
    loop = ScriptedStressLoop([_stress(failures=0, total=10)])
    llm = FakeLLM()

    ctx = FailureContext(
        repo_clone_url="file:///dev/null", repo_full_name="o/r",
        commit_sha="HEAD", workflow_run_id=1, workflow_name="CI", branch="main",
        failed_tests=[FailedTest(name="test_x", test_command="true")],
    )
    outcome = await run_autopsy(ctx, cfg, sandbox=sb, stress_loop=loop, llm_client=llm)
    assert outcome.tests_attempted == 1
    assert llm.calls == 0  # stable -> no autopsy
    assert outcome.reports[0].verdict == "stable"


@pytest.mark.asyncio
async def test_orchestrator_classifies_consistently_failing_and_skips_autopsy(tmp_path):
    cfg = AgentConfig(use_docker=False, workdir=tmp_path, dry_run=True,
                     stress_runs=10, verify_runs=10, open_pr=False)
    _init_repo(tmp_path / "repo")
    sb = FakeSandbox(cfg, tmp_path / "repo")
    loop = ScriptedStressLoop([_stress(failures=10, total=10)])
    llm = FakeLLM()

    ctx = FailureContext(
        repo_clone_url="file:///dev/null", repo_full_name="o/r",
        commit_sha="HEAD", workflow_run_id=1, workflow_name="CI", branch="main",
        failed_tests=[FailedTest(name="test_x", test_command="false")],
    )
    outcome = await run_autopsy(ctx, cfg, sandbox=sb, stress_loop=loop, llm_client=llm)
    assert llm.calls == 0  # consistently failing -> no autopsy
    assert outcome.reports[0].verdict == "consistently_failing"


@pytest.mark.asyncio
async def test_orchestrator_runs_full_autopsy_for_flaky_test(tmp_path):
    cfg = AgentConfig(use_docker=False, workdir=tmp_path, dry_run=True,
                     stress_runs=50, verify_runs=50, open_pr=False)
    _init_repo(tmp_path / "repo")
    sb = FakeSandbox(cfg, tmp_path / "repo")
    # First call (stress): 8/50 flaky. Second call (verify): 0/50 fixed.
    loop = ScriptedStressLoop([_stress(failures=8, total=50), _stress(failures=0, total=50)])
    llm = FakeLLM(patch_diff="")  # empty patch -> apply skipped, no verify run

    ctx = FailureContext(
        repo_clone_url="file:///dev/null", repo_full_name="o/r",
        commit_sha="HEAD", workflow_run_id=1, workflow_name="CI", branch="main",
        failed_tests=[FailedTest(
            name="test_x", test_command="true",
            test_file="tests/test_x.py",
        )],
    )
    outcome = await run_autopsy(ctx, cfg, sandbox=sb, stress_loop=loop, llm_client=llm)
    assert llm.calls == 1  # autopsy -> LLM called once
    report = outcome.reports[0]
    assert report.verdict == "flaky"
    assert report.failures_before == 8
    assert report.failures_after == 8  # no patch applied, so unchanged
    assert "stub root cause" in report.root_cause


@pytest.mark.asyncio
async def test_orchestrator_applies_patch_and_verifies(tmp_path):
    """When the LLM returns a real patch, the orchestrator applies + verifies."""
    cfg = AgentConfig(use_docker=False, workdir=tmp_path, dry_run=True,
                     stress_runs=50, verify_runs=50, open_pr=False)
    _init_repo(tmp_path / "repo")
    # Append a line we can patch.
    f = tmp_path / "repo" / "tests" / "test_x.py"
    f.write_text("x = 1\n")
    subprocess.run(["git", "-C", str(tmp_path / "repo"), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path / "repo"), "commit", "-q", "-m", "x"], check=True)

    sb = FakeSandbox(cfg, tmp_path / "repo")
    loop = ScriptedStressLoop([_stress(failures=8, total=50), _stress(failures=0, total=50)])
    patch = "--- a/tests/test_x.py\n+++ b/tests/test_x.py\n@@ -1 +1,2 @@\n x = 1\n+y = 2\n"
    llm = FakeLLM(patch_diff=patch)

    ctx = FailureContext(
        repo_clone_url="file:///dev/null", repo_full_name="o/r",
        commit_sha="HEAD", workflow_run_id=1, workflow_name="CI", branch="main",
        failed_tests=[FailedTest(
            name="test_x", test_command="true", test_file="tests/test_x.py",
        )],
    )
    outcome = await run_autopsy(ctx, cfg, sandbox=sb, stress_loop=loop, llm_client=llm)
    report = outcome.reports[0]
    assert report.verdict == "fixed"
    assert report.failures_before == 8
    assert report.failures_after == 0
    assert "y = 2" in f.read_text()
