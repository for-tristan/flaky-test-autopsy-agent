"""The orchestrator: ties every stage of the autopsy pipeline together.

This module is the only place that knows the full sequence:

    trigger -> clone -> stress-loop -> classify -> autopsy -> patch
            -> verify -> (push branch) -> open PR

Every stage takes plain dataclasses and returns plain dataclasses, so the
orchestrator can be driven end-to-end in tests by injecting fakes for the
sandbox, stress loop, LLM client and GitHub transport.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from agent.config import AgentConfig
from agent.git_autopsy import perform_autopsy
from agent.github_pr import create_pull_request, open_self_healing_pr
from agent.llm_patch import LLMClient, apply_patch, generate_patch
from agent.models import (
    AutopsyReport,
    FailureContext,
    GitAutopsyReport,
    PatchResult,
    PRTarget,
    StressResult,
    VerifyResult,
)
from agent.sandbox import Sandbox, make_sandbox
from agent.stress_loop import StressLoop, make_stress_loop

log = logging.getLogger("flaky.orchestrator")


@dataclass
class AutopsyOutcome:
    """Summary of one autopsy run, suitable for logging / webhook response."""

    repo_full_name: str
    commit_sha: str
    tests_attempted: int
    tests_fixed: int
    reports: list[AutopsyReport]
    pr_urls: list[str]
    errors: list[str]

    @property
    def ok(self) -> bool:
        return not self.errors


async def run_autopsy(
    ctx: FailureContext,
    cfg: AgentConfig,
    *,
    sandbox: Optional[Sandbox] = None,
    stress_loop: Optional[StressLoop] = None,
    llm_client: Optional[LLMClient] = None,
) -> AutopsyOutcome:
    """Run the full pipeline for every failed test in ``ctx``.

    Optional injection parameters exist for tests; in production all of them
    are None and the real implementations are used.
    """
    sb = sandbox or make_sandbox(cfg)
    loop = stress_loop or make_stress_loop(cfg)

    reports: list[AutopsyReport] = []
    pr_urls: list[str] = []
    errors: list[str] = []
    fixed = 0

    if not ctx.failed_tests:
        log.warning("No failed tests supplied for run_id=%s", ctx.workflow_run_id)
        # In production we would call github_pr.fetch_failed_tests here.

    try:
        repo_dir = sb.clone_repo(ctx.repo_clone_url, ctx.commit_sha)
    except Exception as exc:
        log.exception("Failed to clone repo")
        errors.append(f"clone: {exc}")
        return AutopsyOutcome(
            repo_full_name=ctx.repo_full_name,
            commit_sha=ctx.commit_sha,
            tests_attempted=0,
            tests_fixed=0,
            reports=[],
            pr_urls=[],
            errors=errors,
        )

    try:
        for test in ctx.failed_tests:
            try:
                report, pr_url = await _autopsy_one(
                    cfg, sb, loop, llm_client, repo_dir, ctx, test
                )
            except Exception as exc:
                log.exception("Autopsy failed for test=%s", test.name)
                errors.append(f"{test.name}: {exc}")
                continue
            if report is not None:
                reports.append(report)
                if report.failures_after == 0 and report.failures_before > 0:
                    fixed += 1
            if pr_url:
                pr_urls.append(pr_url)
    finally:
        sb.cleanup()

    return AutopsyOutcome(
        repo_full_name=ctx.repo_full_name,
        commit_sha=ctx.commit_sha,
        tests_attempted=len(ctx.failed_tests),
        tests_fixed=fixed,
        reports=reports,
        pr_urls=pr_urls,
        errors=errors,
    )


async def _autopsy_one(
    cfg: AgentConfig,
    sandbox: Sandbox,
    stress_loop: StressLoop,
    llm_client: Optional[LLMClient],
    repo_dir: Path,
    ctx: FailureContext,
    test,
) -> Optional[AutopsyReport]:
    """Run a single test through the full pipeline. Returns its autopsy report."""
    log.info("Stress-testing test=%s for %d runs", test.name, cfg.stress_runs)
    stress: StressResult = stress_loop.run(
        sandbox, repo_dir, test.test_command, cfg.stress_runs, cfg
    )
    log.info(
        "Stress result: verdict=%s failures=%d/%d",
        stress.verdict, stress.failures, stress.total,
    )

    # Classify: only flaky tests get an autopsy.
    if not cfg.is_flaky(stress.failures, stress.total):
        log.info(
            "Test %s classified as %s (not flaky); skipping autopsy",
            test.name, stress.verdict,
        )
        return AutopsyReport(
            repo_full_name=ctx.repo_full_name,
            commit_sha=ctx.commit_sha,
            test_name=test.name,
            verdict=stress.verdict,
            failures_before=stress.failures,
            failures_after=stress.failures,
            stress_runs=stress.total,
            verify_runs=0,
            root_cause="Not flaky -- no autopsy performed.",
            explanation=(
                "Test was either consistently failing (environmental / real "
                "bug) or consistently passing. The agent only opens PRs for "
                "intermittent failures."
            ),
            affected_files=[],
        ), None

    autopsy: GitAutopsyReport = perform_autopsy(repo_dir, test)
    patch: PatchResult = generate_patch(test.name, stress, autopsy, cfg, llm_client)

    if patch.is_empty():
        log.warning("LLM returned an empty patch; skipping apply/verify/PR")
        return AutopsyReport(
            repo_full_name=ctx.repo_full_name,
            commit_sha=ctx.commit_sha,
            test_name=test.name,
            verdict="flaky",
            failures_before=stress.failures,
            failures_after=stress.failures,
            stress_runs=stress.total,
            verify_runs=0,
            root_cause=patch.root_cause or "LLM produced no patch.",
            explanation=patch.explanation,
            affected_files=patch.affected_files,
        ), None

    # Apply, verify, and (optionally) open the self-healing PR.
    applied = apply_patch(repo_dir, patch.patch_diff)
    if not applied:
        log.warning("Patch did not apply cleanly; aborting fix for %s", test.name)
        return AutopsyReport(
            repo_full_name=ctx.repo_full_name,
            commit_sha=ctx.commit_sha,
            test_name=test.name,
            verdict="flaky",
            failures_before=stress.failures,
            failures_after=stress.failures,
            stress_runs=stress.total,
            verify_runs=0,
            root_cause=patch.root_cause,
            explanation="Patch failed to apply: " + patch.explanation,
            affected_files=patch.affected_files,
        ), None

    verify: StressResult = stress_loop.run(
        sandbox, repo_dir, test.test_command, cfg.verify_runs, cfg
    )
    log.info(
        "Verify result: failures=%d/%d", verify.failures, verify.total,
    )

    report = AutopsyReport(
        repo_full_name=ctx.repo_full_name,
        commit_sha=ctx.commit_sha,
        test_name=test.name,
        verdict="flaky" if verify.failures else "fixed",
        failures_before=stress.failures,
        failures_after=verify.failures,
        stress_runs=stress.total,
        verify_runs=verify.total,
        root_cause=patch.root_cause,
        explanation=patch.explanation,
        affected_files=patch.affected_files,
    )

    if cfg.open_pr and verify.failures == 0:
        pr_url = await _open_pr(cfg, ctx, repo_dir, test, report, patch)
    else:
        pr_url = None

    return report, pr_url


async def _open_pr(
    cfg: AgentConfig,
    ctx: FailureContext,
    repo_dir: Path,
    test,
    report: AutopsyReport,
    patch: PatchResult,
) -> None:
    """Create a fix branch, push it, and open the self-healing PR."""
    branch = f"{cfg.pr_branch_prefix}/{_slug(test.name)}-{ctx.commit_sha[:7]}"
    log.info("Opening self-healing PR branch=%s", branch)

    # Create + switch to the branch locally, commit the patch, push.
    _git(repo_dir, "checkout", "-b", branch)
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", f"fix(flaky): {test.name}\n\n{patch.explanation}")

    if cfg.dry_run:
        log.warning("DRY_RUN=1 -- skipping push + PR open")
        return None

    token = cfg.effective_token()
    if not token:
        log.warning("No GITHUB_TOKEN -- skipping push + PR open")
        return None

    # Push using the token over HTTPS without ever writing it to a file.
    push_url = ctx.repo_clone_url
    token = cfg.effective_token()
    if token and push_url.startswith("https://"):
        push_url = push_url.replace("https://", f"https://x-access-token:{token}@", 1)
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "push", push_url, branch],
        capture_output=True, text=True, timeout=60, check=False,
    )
    if proc.returncode != 0:
        log.warning("git push failed: %s", proc.stderr.strip()[:500])
        return None

    try:
        pr = open_self_healing_pr(
            cfg,
            repo_full_name=ctx.repo_full_name,
            base_branch=cfg.pr_base_branch,
            head_branch=branch,
            pr_title=f"fix(flaky): self-healing patch for `{test.name}`",
            pr_body=report.to_markdown(),
        )
        url = pr.get("html_url", "")
        if url:
            log.info("PR opened: %s", url)
        return url if url else None
    except RuntimeError as exc:
        log.warning("PR open failed: %s", exc)
        return None


def _slug(name: str) -> str:
    import re
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")
    return (s[:40] or "test")


def _git(repo_dir: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True, text=True, timeout=30, check=False,
    )
    return proc.stdout
