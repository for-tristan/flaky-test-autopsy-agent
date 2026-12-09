"""MCP server exposing the Flaky Test Autopsy Agent as structured tools.

This lets Claude Desktop and Claude Code call the autopsy pipeline as MCP
tools instead of shelling out to the CLI. The tools map 1:1 to the real entry
points in :mod:`agent.orchestrator`, :mod:`agent.git_autopsy`,
:mod:`agent.stress_loop`, and :mod:`agent.llm_patch`, so behaviour is identical
to the CLI / webhook paths.

Run it with::

    python -m agent.mcp_server

Claude Code picks it up from the repo's ``.mcp.json``; for Claude Desktop add
the server block to ``claude_desktop_config.json`` (see
``references/claude-integration.md``).

The ``mcp`` package is an optional dependency (``pip install -e ".[mcp]"``).
If it is missing, importing this module prints a clear install hint instead
of crashing, so the rest of the package still imports cleanly.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("flaky.mcp")

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as _exc:  # pragma: no cover - exercised only without `mcp`
    raise ImportError(
        "The `mcp` package is required to run the MCP server.\n"
        'Install it with:  pip install -e ".[mcp]"'
    ) from _exc


# --- dataclass -> dict helpers (keep MCP responses small & JSON-safe) ----

_MAX_TEXT = 4000  # cap any single text field so a tool response stays bounded


def _trunc(text: str, limit: int = _MAX_TEXT) -> str:
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... (truncated, {len(text) - limit} more chars)"


def _stress_to_dict(stress) -> dict[str, Any]:
    return {
        "total": stress.total,
        "failures": stress.failures,
        "passes": stress.passes,
        "flakiness_ratio": round(stress.flakiness_ratio, 4),
        "verdict": stress.verdict,
        "first_failure_log": _trunc(stress.first_failure_log),
        "representative_stack_trace": _trunc(stress.representative_stack_trace),
        "runs": [
            {
                "index": r.index,
                "exit_code": r.exit_code,
                "duration_sec": round(r.duration_sec, 3),
                "timed_out": r.timed_out,
            }
            for r in stress.runs
        ],
    }


def _autopsy_to_dict(report) -> dict[str, Any]:
    return {
        "test_file_path": report.test_file_path,
        "impl_file_paths": report.impl_file_paths,
        "recent_commits": report.recent_commits[:5],
        "blame_snippet": _trunc(report.blame_snippet, 2000),
        "notes": report.notes,
        # Contents are deliberately omitted from the default response to keep
        # it small; the LLM that called this tool already has the file paths
        # and can read them with its own Read tool if it wants the source.
        "test_file_content_chars": len(report.test_file_content),
        "impl_file_content_chars": [len(c) for c in report.impl_file_contents],
    }


def _patch_to_dict(patch) -> dict[str, Any]:
    return {
        "patch_diff": _trunc(patch.patch_diff, 8000),
        "explanation": _trunc(patch.explanation),
        "root_cause": _trunc(patch.root_cause),
        "affected_files": patch.affected_files,
        "confidence": patch.confidence,
        "is_empty": patch.is_empty(),
    }


def _report_to_dict(report) -> dict[str, Any]:
    return {
        "repo_full_name": report.repo_full_name,
        "commit_sha": report.commit_sha,
        "test_name": report.test_name,
        "verdict": report.verdict,
        "failures_before": report.failures_before,
        "failures_after": report.failures_after,
        "stress_runs": report.stress_runs,
        "verify_runs": report.verify_runs,
        "root_cause": _trunc(report.root_cause),
        "explanation": _trunc(report.explanation),
        "affected_files": report.affected_files,
        "markdown": report.to_markdown(),
    }


# --- shared context / config builders ------------------------------------

def _clone_url(repo: str) -> str:
    """Normalise a repo argument into a git clone URL."""
    if repo.startswith("http") or repo.startswith("git@") or repo.startswith("file://"):
        return repo
    # local path -> file:// form expected by the sandbox
    return "file://" + str(Path(repo).resolve()).rstrip("/")


def _build_cfg(**overrides) -> "Any":
    from agent.config import load_config

    return load_config(**overrides)


def _infer_test_meta(test_command: str) -> tuple[str, str]:
    """Best-effort (test_file, test_name) parsed from a test command string.

    Lets the git autopsy locate the test file even when the caller did not pass
    an explicit ``test_name``. Recognises the common runners:

      ``pytest tests/test_foo.py::test_bar``  -> ("tests/test_foo.py", "test_bar")
      ``pytest tests/test_foo.py``            -> ("tests/test_foo.py", "test_foo")
      ``npm test -- -t 'adds numbers'``       -> ("", "adds numbers")
      ``go test -run TestAdd``                -> ("", "TestAdd")

    Falls back to ("", "test-0") so the agent still runs.
    """
    # pytest / python -m pytest [--flags...] <path>[::name]
    # Token-based parse so flags like -q / --tb=short are skipped, not grabbed
    # as the path.
    tokens = test_command.split()
    pytest_idx = None
    for i, tok in enumerate(tokens):
        if tok == "pytest":
            pytest_idx = i
            break
        if (
            tok == "-m"
            and i > 0
            and tokens[i - 1] == "python"
            and i + 1 < len(tokens)
            and tokens[i + 1] == "pytest"
        ):
            pytest_idx = i + 1
            break
    if pytest_idx is not None:
        for tok in tokens[pytest_idx + 1 :]:
            if tok.startswith("-"):  # skip -q, --tb=short, etc.
                continue
            if "::" in tok:
                path, name = tok.split("::", 1)
                return path, name
            return tok, Path(tok).stem
        return "", "test-0"
    # jest: -t 'name' / --testNamePattern 'name'
    m = re.search(r"(?:-t|--testNamePattern)\s+['\"]([^'\"]+)['\"]", test_command)
    if m:
        return "", m.group(1)
    # go test -run Name
    m = re.search(r"-run\s+(\S+)", test_command)
    if m:
        return "", m.group(1)
    return "", "test-0"


def _make_failed_test(test_command: str, test_name: str = ""):
    """Build a FailedTest, inferring name + file from the command when needed."""
    from agent.models import FailedTest

    if test_name:
        return FailedTest(name=test_name, test_command=test_command)
    file_path, inferred_name = _infer_test_meta(test_command)
    return FailedTest(
        name=inferred_name,
        test_command=test_command,
        test_file=file_path or None,
    )


def _build_ctx(repo: str, commit: str, test_command: str, test_name: str):
    from agent.models import FailureContext

    return FailureContext(
        repo_clone_url=_clone_url(repo),
        repo_full_name="local/repo" if not repo.startswith("http") else repo,
        commit_sha=commit or "HEAD",
        workflow_run_id=0,
        workflow_name="mcp",
        branch="mcp",
        failed_tests=[_make_failed_test(test_command, test_name)],
    )


# --- the server + tools --------------------------------------------------

mcp = FastMCP("flaky-test-autopsy")


@mcp.tool()
def flaky_show_config() -> dict[str, Any]:
    """Return the agent's resolved configuration.

    Secret values (GitHub token, LLM API key) are NEVER returned — only whether
    each is set. Use this to debug why a run skipped the push/PR or the LLM
    call.
    """
    cfg = _build_cfg()
    return {
        "stress_runs": cfg.stress_runs,
        "verify_runs": cfg.verify_runs,
        "jitter_max_sec": cfg.jitter_max_sec,
        "per_run_timeout_sec": cfg.per_run_timeout_sec,
        "use_docker": cfg.use_docker,
        "sandbox_image": cfg.sandbox_image,
        "memory_limit": cfg.memory_limit,
        "cpu_throttle_percent": cfg.cpu_throttle_percent,
        "llm_model": cfg.llm_model,
        "llm_max_tokens": cfg.llm_max_tokens,
        "llm_temperature": cfg.llm_temperature,
        "has_llm_api_key": bool(cfg.llm_api_key),
        "has_github_token": bool(cfg.github_token),
        "github_api_url": cfg.github_api_url,
        "github_repo": cfg.github_repo,
        "pr_base_branch": cfg.pr_base_branch,
        "pr_branch_prefix": cfg.pr_branch_prefix,
        "workdir": str(cfg.workdir),
        "dry_run": cfg.dry_run,
        "open_pr": cfg.open_pr,
        "workdir_exists": Path(cfg.workdir).exists(),
    }


@mcp.tool()
def flaky_stress_test(
    repo: str,
    test_command: str,
    commit: str = "HEAD",
    runs: int = 10,
    use_docker: bool = False,
    test_name: str = "",
) -> dict[str, Any]:
    """Reproduce a test under stress and classify it — no patch, no PR.

    Runs ``test_command`` ``runs`` times (with jitter) inside the sandbox,
    then classifies the result:

    - ``stable`` — 0 failures. The test is not currently flaky.
    - ``consistently_failing`` — every run failed. This is a real bug, not
      flakiness; do not generate a patch.
    - ``flaky`` — some runs failed, some passed. Proceed to an autopsy.

    Args:
        repo: local path or git URL of the repo to autopsy.
        test_command: exact shell command that runs the one test in isolation,
            e.g. ``pytest tests/test_foo.py::test_bar``.
        commit: commit SHA to check out (default HEAD).
        runs: number of stress-loop iterations (default 10 for a fast signal;
            raise to 50 once flakiness is suspected).
        use_docker: run inside the Docker sandbox (default False — host mode,
            safe on ephemeral CI runners).
        test_name: optional label for the test in the report.

    Returns:
        The StressResult (verdict, counts, a representative stack trace, and
        per-run exit codes).
    """
    from agent.models import FailedTest
    from agent.sandbox import make_sandbox
    from agent.stress_loop import make_stress_loop

    cfg = _build_cfg(stress_runs=runs, use_docker=use_docker, open_pr=False)
    ctx = _build_ctx(repo, commit, test_command, test_name)
    test = ctx.failed_tests[0]

    sb = make_sandbox(cfg)
    try:
        repo_dir = sb.clone_repo(ctx.repo_clone_url, ctx.commit_sha)
        loop = make_stress_loop(cfg)
        stress = loop.run(sb, repo_dir, test.test_command, runs, cfg)
        return {
            "ok": True,
            "repo": ctx.repo_full_name,
            "commit": ctx.commit_sha,
            "test": test.name,
            **_stress_to_dict(stress),
        }
    except Exception as exc:
        log.exception("flaky_stress_test failed")
        return {"ok": False, "error": str(exc)}
    finally:
        try:
            sb.cleanup()
        except Exception:
            pass


@mcp.tool()
def flaky_git_autopsy(
    repo: str,
    test_command: str,
    commit: str = "HEAD",
    test_name: str = "",
    use_docker: bool = False,
) -> dict[str, Any]:
    """Gather root-cause evidence (git blame, recent commits, impl files) for a test.

    Clones/checkout the repo, locates the test file, infers the implementation
    files it imports, pulls the recent commit history + diffs for those files,
    and runs ``git blame`` on the test file. This is exactly the context bundle
    that feeds the LLM patch prompt — useful on its own when you want to see
    the evidence without spending an LLM call.

    Args:
        repo: local path or git URL.
        test_command: the isolated test command (used to infer the test file).
        commit: commit SHA to check out (default HEAD).
        test_name: optional label; also helps locate the test file.
        use_docker: clone via the Docker sandbox (default False).

    Returns:
        A GitAutopsyReport (file paths, recent commits with diffs, blame
        excerpt, and notes). Full file contents are omitted to keep the
        response small; read the paths directly if you need the source.
    """
    from agent.git_autopsy import perform_autopsy
    from agent.sandbox import make_sandbox

    cfg = _build_cfg(use_docker=use_docker, open_pr=False)
    ctx = _build_ctx(repo, commit, test_command, test_name)
    test = _make_failed_test(test_command, test_name)

    sb = make_sandbox(cfg)
    try:
        repo_dir = sb.clone_repo(ctx.repo_clone_url, ctx.commit_sha)
        report = perform_autopsy(repo_dir, test)
        return {"ok": True, **_autopsy_to_dict(report)}
    except Exception as exc:
        log.exception("flaky_git_autopsy failed")
        return {"ok": False, "error": str(exc)}
    finally:
        try:
            sb.cleanup()
        except Exception:
            pass


@mcp.tool()
def flaky_propose_patch(
    repo: str,
    test_command: str,
    commit: str = "HEAD",
    stress_runs: int = 50,
    test_name: str = "",
    use_docker: bool = False,
) -> dict[str, Any]:
    """Draft an LLM patch for a flaky test — stress + autopsy + LLM, no apply, no PR.

    Runs the stress loop to confirm flakiness and capture a stack trace,
    gathers the git autopsy evidence, then calls the LLM to produce a patch.
    The patch is returned but NOT applied and no PR is opened — the caller
    reviews it first.

    Requires ``LLM_API_KEY`` (or ``ANTHROPIC_API_KEY``) in the environment.
    Set ``FLAKY_DRY_RUN=1`` to stub the LLM instead (returns an empty patch).

    Args:
        repo: local path or git URL.
        test_command: the isolated test command.
        commit: commit SHA to check out (default HEAD).
        stress_runs: stress-loop iterations (default 50).
        test_name: optional label.
        use_docker: run inside the Docker sandbox (default False).

    Returns:
        The StressResult, the GitAutopsyReport, and the proposed PatchResult
        (root_cause, explanation, affected_files, confidence, patch_diff).
    """
    from agent.git_autopsy import perform_autopsy
    from agent.llm_patch import generate_patch
    from agent.sandbox import make_sandbox
    from agent.stress_loop import make_stress_loop

    cfg = _build_cfg(stress_runs=stress_runs, use_docker=use_docker, open_pr=False)
    ctx = _build_ctx(repo, commit, test_command, test_name)
    test = _make_failed_test(test_command, test_name)

    sb = make_sandbox(cfg)
    try:
        repo_dir = sb.clone_repo(ctx.repo_clone_url, ctx.commit_sha)
        loop = make_stress_loop(cfg)
        stress = loop.run(sb, repo_dir, test.test_command, stress_runs, cfg)

        if not cfg.is_flaky(stress.failures, stress.total):
            return {
                "ok": True,
                "skipped_autopsy": True,
                "reason": f"Test classified as '{stress.verdict}' — only flaky "
                "tests get an LLM patch. No patch generated.",
                **_stress_to_dict(stress),
            }

        autopsy = perform_autopsy(repo_dir, test)
        patch = generate_patch(test.name, stress, autopsy, cfg)
        return {
            "ok": True,
            "skipped_autopsy": False,
            "stress": _stress_to_dict(stress),
            "autopsy": _autopsy_to_dict(autopsy),
            **_patch_to_dict(patch),
        }
    except Exception as exc:
        log.exception("flaky_propose_patch failed")
        return {"ok": False, "error": str(exc)}
    finally:
        try:
            sb.cleanup()
        except Exception:
            pass


@mcp.tool()
async def flaky_run_autopsy(
    repo: str,
    test_command: str,
    commit: str = "HEAD",
    stress_runs: int = 50,
    verify_runs: int = 50,
    test_name: str = "",
    use_docker: bool = False,
    dry_run: bool = False,
    open_pr: bool = True,
) -> dict[str, Any]:
    """Run the FULL flaky-test autopsy pipeline end-to-end.

    Stress → classify → git autopsy → LLM patch → apply → re-verify under
    stress → (optionally) open a self-healing PR. This is the one-shot tool:
    use it when the user wants the agent to take a flaky test all the way to a
    verified PR.

    A PR is opened only when ALL of these hold: ``open_pr`` is true,
    ``dry_run`` is false, a ``GITHUB_TOKEN`` is set, and the post-patch stress
    loop returns 0 failures. Otherwise the patch is still applied + verified
    locally; the response explains why no PR was opened.

    Args:
        repo: local path or git URL.
        test_command: the isolated test command.
        commit: commit SHA to check out (default HEAD).
        stress_runs: reproduction iterations (default 50).
        verify_runs: post-patch verification iterations (default 50).
        test_name: optional label.
        use_docker: run inside the Docker sandbox (default False — safe on
            ephemeral CI runners; enable for untrusted repos on a host).
        dry_run: stub the LLM and skip push/PR (default False).
        open_pr: open a PR if the patch verifies (default True).

    Returns:
        An AutopsyOutcome: per-test reports (verdict, before/after counts,
        root cause, affected files, the full markdown report), any PR URLs,
        and any errors.
    """
    from agent.orchestrator import run_autopsy

    cfg = _build_cfg(
        stress_runs=stress_runs,
        verify_runs=verify_runs,
        use_docker=use_docker,
        dry_run=dry_run,
        open_pr=open_pr,
    )
    ctx = _build_ctx(repo, commit, test_command, test_name)

    try:
        outcome = await run_autopsy(ctx, cfg)
        return {
            "ok": outcome.ok,
            "repo_full_name": outcome.repo_full_name,
            "commit_sha": outcome.commit_sha,
            "tests_attempted": outcome.tests_attempted,
            "tests_fixed": outcome.tests_fixed,
            "reports": [_report_to_dict(r) for r in outcome.reports],
            "pr_urls": outcome.pr_urls,
            "errors": outcome.errors,
            "dry_run": dry_run,
            "open_pr_requested": open_pr,
        }
    except Exception as exc:
        log.exception("flaky_run_autopsy failed")
        return {"ok": False, "error": str(exc)}


def main() -> None:
    """Entry point for ``python -m agent.mcp_server``."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    mcp.run()


if __name__ == "__main__":
    main()
