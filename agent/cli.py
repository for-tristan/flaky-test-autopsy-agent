"""Command-line interface for the Flaky Test Autopsy Agent.

Two subcommands:

* ``serve``  -- start the webhook receiver (``uvicorn agent.webhook:app``).
* ``run``    -- run a one-shot autopsy against a local checkout, a repo URL,
                 or a GitHub workflow_run id. Useful for manual triggering and
                 for the in-CI GitHub Action.

Examples::

    # Standalone, against a local repo + a single test command
    flaky-autopsy run --repo ./my-repo --test "pytest tests/test_foo.py::test_bar" \
        --stress-runs 50 --verify-runs 50

    # Triggered by a GitHub workflow_run id
    flaky-autopsy run --github-repo owner/name --run-id 123456

    # Start the webhook server
    flaky-autopsy serve --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Optional, Sequence

from agent.config import AgentConfig, load_config
from agent.models import FailedTest, FailureContext


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="flaky-autopsy",
        description="Autopsy flaky tests and open self-healing PRs.",
    )
    p.add_argument("-v", "--verbose", action="count", default=0, help="increase log verbosity")
    p.add_argument("--dry-run", action="store_true", help="no side effects; stub the LLM")

    sub = p.add_subparsers(dest="cmd", required=True)

    serve = sub.add_parser("serve", help="start the webhook receiver")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8080)

    run = sub.add_parser("run", help="run a one-shot autopsy")
    run.add_argument("--repo", help="local path or git URL to autopsy")
    run.add_argument("--commit", default="HEAD", help="commit sha to check out")
    run.add_argument("--github-repo", help="owner/name -- pulls failed tests from GitHub")
    run.add_argument("--run-id", type=int, help="GitHub workflow_run id to autopsy")
    run.add_argument("--test", action="append", default=[], help="test command (repeatable)")
    run.add_argument("--test-name", action="append", default=[], help="name for each --test")
    run.add_argument("--stress-runs", type=int, default=50)
    run.add_argument("--verify-runs", type=int, default=50)
    run.add_argument("--no-pr", action="store_true", help="do not open a PR even if fixed")
    run.add_argument("--use-docker", dest="use_docker", action="store_true", default=True)
    run.add_argument("--no-docker", dest="use_docker", action="store_false")
    return p


def _configure_logging(verbosity: int) -> None:
    level = logging.WARNING - 10 * verbosity
    logging.basicConfig(
        level=max(level, logging.DEBUG),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    overrides = {}
    if args.dry_run:
        overrides["dry_run"] = True
    if hasattr(args, "stress_runs"):
        overrides["stress_runs"] = args.stress_runs
        overrides["verify_runs"] = args.verify_runs
        overrides["open_pr"] = not args.no_pr
        overrides["use_docker"] = args.use_docker

    cfg = load_config(**overrides)

    if args.cmd == "serve":
        return _serve(cfg, args.host, args.port)
    if args.cmd == "run":
        return _run(cfg, args)
    parser.error(f"unknown command {args.cmd!r}")
    return 2


def _serve(cfg: AgentConfig, host: str, port: int) -> int:
    import uvicorn

    from agent.webhook import create_app

    app = create_app(cfg)
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


def _run(cfg: AgentConfig, args: argparse.Namespace) -> int:
    import asyncio

    from agent.orchestrator import run_autopsy

    failed_tests: list[FailedTest] = []
    if args.github_repo and args.run_id:
        from agent.github_pr import fetch_failed_tests

        cfg.github_repo = args.github_repo
        failed_tests = fetch_failed_tests(cfg, args.github_repo, args.run_id)
        if not failed_tests:
            print("No failed tests found for run_id=%s" % args.run_id, file=sys.stderr)
            return 1
    elif args.test:
        names = args.test_name or [f"test-{i+1}" for i in range(len(args.test))]
        for cmd, name in zip(args.test, names):
            failed_tests.append(FailedTest(name=name, test_command=cmd))
    else:
        print("Provide --test or --github-repo/--run-id", file=sys.stderr)
        return 2

    # Build the FailureContext.
    if args.repo:
        repo_arg = args.repo
        if repo_arg.startswith("http") or repo_arg.startswith("git@"):
            clone_url = repo_arg
        else:
            # local path -- clone_url expects a git URL; use file:// form.
            clone_url = "file://" + str(repo_arg.rstrip("/"))
    elif args.github_repo:
        clone_url = f"https://github.com/{args.github_repo}.git"
    else:
        print("Provide --repo or --github-repo", file=sys.stderr)
        return 2

    ctx = FailureContext(
        repo_clone_url=clone_url,
        repo_full_name=args.github_repo or "local/repo",
        commit_sha=args.commit,
        workflow_run_id=args.run_id or 0,
        workflow_name="cli",
        branch="cli",
        failed_tests=failed_tests,
    )

    outcome = asyncio.run(run_autopsy(ctx, cfg))
    print("\n=== Autopsy summary ===")
    print(f"repo:       {outcome.repo_full_name}")
    print(f"commit:     {outcome.commit_sha}")
    print(f"attempted:  {outcome.tests_attempted}")
    print(f"fixed:      {outcome.tests_fixed}")
    for r in outcome.reports:
        print(f"- {r.test_name}: {r.verdict} "
              f"({r.failures_before}/{r.stress_runs} -> {r.failures_after}/{r.verify_runs})")
    for url in outcome.pr_urls:
        print(f"PR: {url}")
    for err in outcome.errors:
        print(f"ERROR: {err}", file=sys.stderr)
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
