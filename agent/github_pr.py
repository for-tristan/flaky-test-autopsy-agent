"""GitHub integration: discover failed tests, push fix branches, open PRs.

The functions here are the only ones that talk to the GitHub REST API. They
are deliberately small and side-effect-free at the module level so they can
be unit-tested by injecting a fake transport.

Authentication: reads ``cfg.github_token``. The token is never logged.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

from agent.config import AgentConfig
from agent.models import FailedTest, PRTarget

log = logging.getLogger("flaky.github")


def _api(cfg: AgentConfig, method: str, path: str, body: Optional[dict] = None) -> dict:
    """Perform an authenticated GitHub API call.

    Raises :class:`RuntimeError` on non-2xx responses with the body included
    so callers can decide whether to retry or give up.
    """
    token = cfg.effective_token()
    if not token:
        raise RuntimeError("No GITHUB_TOKEN configured.")

    url = path if path.startswith("http") else cfg.github_api_url.rstrip("/") + "/" + path.lstrip("/")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "flaky-test-autopsy-agent/0.1",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API {method} {url} -> HTTP {exc.code}: {body_text[:500]}") from exc

    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}


def fetch_failed_tests(cfg: AgentConfig, repo_full_name: str, run_id: int) -> list[FailedTest]:
    """Use the GitHub Actions API to enumerate failed tests in a workflow run.

    Pulls per-job logs (zip archive), scans them for canonical failure
    markers of common runners (pytest, jest, mocha, go test) and turns each
    into a :class:`FailedTest`. Falls back to failed step names when no
    test names can be parsed.
    """
    import io, re, zipfile

    jobs = _api(cfg, "GET", f"repos/{repo_full_name}/actions/runs/{run_id}/jobs")
    failed: list[FailedTest] = []
    seen: set[str] = set()

    def _add(name: str, runner: str, command: str) -> None:
        if name in seen:
            return
        seen.add(name)
        failed.append(FailedTest(name=name, test_command=command, runner=runner))

    # Regexes for common runners.
    patterns = [
        ("pytest", re.compile(r"FAILED\s+([^\s]+)"), "pytest {name}"),
        ("jest", re.compile(r"✕\s+(.+?)(?:\s+\(\d"), "npx jest -t {name!r}"),
        ("go", re.compile(r"--- FAIL:\s+(\S+)"), "go test -run {name} ./..."),
    ]

    for job in jobs.get("jobs", []):
        if job.get("conclusion") != "failure":
            continue
        # Try to fetch job logs.
        log_text = ""
        try:
            token = cfg.effective_token()
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo_full_name}/actions/jobs/{job['id']}/logs",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "flaky-test-autopsy-agent/0.1"},
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
                for info in zf.infolist():
                    log_text += zf.read(info).decode("utf-8", errors="replace") + "\n"
            except zipfile.BadZipFile:
                log_text = data.decode("utf-8", errors="replace")
        except Exception:
            log_text = ""

        matched = False
        for runner, regex, cmd_tpl in patterns:
            for m in regex.finditer(log_text):
                name = m.group(1).strip().rstrip(":")
                cmd = cmd_tpl.format(name=name)
                _add(name, runner, cmd)
                matched = True

        if not matched:
            for step in job.get("steps", []):
                if step.get("conclusion") != "failure":
                    continue
                name = step.get("name", "unknown-test")
                _add(name, "unknown", f"npm test -- --testNamePattern={name!r}")

    return failed


def list_workflow_runs(cfg: AgentConfig, repo_full_name: str, limit: int = 5) -> list[dict]:
    """Return the most recent workflow runs (debug helper)."""
    data = _api(cfg, "GET", f"repos/{repo_full_name}/actions/runs?per_page={limit}")
    return data.get("workflow_runs", [])


def create_branch(cfg: AgentConfig, repo_full_name: str, base_sha: str, new_branch: str) -> dict:
    """Create ``new_branch`` pointing at ``base_sha`` via the refs API."""
    return _api(
        cfg,
        "POST",
        f"repos/{repo_full_name}/git/refs",
        {"ref": f"refs/heads/{new_branch}", "sha": base_sha},
    )


def commit_patch(
    cfg: AgentConfig,
    repo_full_name: str,
    branch: str,
    patch_diff: str,
    message: str,
) -> dict:
    """Apply ``patch_diff`` to ``branch`` by creating a commit through the API.

    We use the low-level ``createBlob -> createTree -> createCommit ->
    updateRef`` dance so the agent never needs write access to git push
    credentials beyond the token.
    """
    import re

    file_hunks = re.findall(r"^\+\+\+ b/(.+)$", patch_diff, re.MULTILINE)
    if not file_hunks:
        raise RuntimeError("Patch contains no file headers; cannot commit.")

    # For each file we need the full new content. Easiest robust path: ask the
    # caller to provide a repo dir with the patch already applied, then read
    # the resulting file contents from disk. That logic lives in the
    # orchestrator; here we accept the patch text only for the simple case
    # where the caller has already pushed via git. We surface a clear error
    # otherwise.
    raise NotImplementedError(
        "commit_patch via API requires the orchestrator's blob-upload path; "
        "use create_pull_request_with_pushed_branch instead."
    )


def create_pull_request(target: PRTarget, cfg: AgentConfig) -> dict:
    """Open a PR from ``target.head_branch`` into ``target.base_branch``."""
    return _api(
        cfg,
        "POST",
        f"repos/{target.repo_full_name}/pulls",
        {
            "title": target.title,
            "body": target.body,
            "head": target.head_branch,
            "base": target.base_branch,
            "maintainer_can_modify": True,
        },
    )


def open_self_healing_pr(
    cfg: AgentConfig,
    repo_full_name: str,
    base_branch: str,
    head_branch: str,
    pr_title: str,
    pr_body: str,
) -> dict:
    """Convenience wrapper that just opens the PR (assumes branch already pushed).

    The orchestrator pushes the branch via the local git remote using the
    token, then calls this to open the PR. Keeping push out of this module
    means we can mock the whole GitHub surface in tests by stubbing
    :func:`_api`.
    """
    target = PRTarget(
        repo_full_name=repo_full_name,
        head_branch=head_branch,
        base_branch=base_branch,
        commit_sha="",
        title=pr_title,
        body=pr_body,
        patch_diff="",
    )
    return create_pull_request(target, cfg)
