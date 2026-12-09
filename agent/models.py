"""Typed data structures shared across the agent pipeline.

These models describe the data that flows between stages:

    WebhookPayload  -> FailureContext  -> StressResult
                                           -> AutopsyContext -> PatchResult -> PRTarget

Keeping them in one module makes the contract between stages explicit and
lets unit tests construct fixtures without duplicating field names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class WebhookPayload:
    """Minimal, defensively-parsed view of a GitHub ``workflow_run`` webhook.

    GitHub payloads are large and vary by event; we only keep the fields the
    agent actually needs, and tolerate missing keys so a malformed webhook
    never crashes the receiver.
    """

    action: str
    repo_clone_url: str
    repo_full_name: str  # "owner/name"
    head_sha: str
    workflow_run_id: int
    workflow_name: str
    conclusion: str
    branch: str
    raw: dict

    @classmethod
    def from_github_event(cls, payload: dict) -> Optional["WebhookPayload"]:
        """Parse a GitHub webhook body. Returns None if it is not a failed run."""
        if not isinstance(payload, dict):
            return None
        action = payload.get("action")
        workflow_run = payload.get("workflow_run") or {}
        repository = payload.get("repository") or {}
        conclusion = workflow_run.get("conclusion")

        # We only care about completed runs that ended in failure.
        if action != "completed" or conclusion != "failure":
            return None

        repo_clone_url = repository.get("clone_url", "")
        repo_full_name = repository.get("full_name", "")
        head_sha = workflow_run.get("head_sha", "")
        try:
            workflow_run_id = int(workflow_run.get("id"))
        except (TypeError, ValueError):
            workflow_run_id = 0
        workflow_name = workflow_run.get("name", "")
        head_branch = (workflow_run.get("head_branch") or "")

        if not repo_clone_url or not head_sha or not workflow_run_id:
            return None

        return cls(
            action=action,
            repo_clone_url=repo_clone_url,
            repo_full_name=repo_full_name,
            head_sha=head_sha,
            workflow_run_id=workflow_run_id,
            workflow_name=workflow_name,
            conclusion=conclusion,
            branch=head_branch,
            raw=payload,
        )


@dataclass
class FailedTest:
    """A single test the agent intends to autopsy."""

    name: str
    test_command: str  # exact command to run this test in isolation
    test_file: Optional[str] = None
    runner: str = "unknown"  # pytest | jest | go | unknown


@dataclass
class FailureContext:
    """Everything we know about a CI failure at trigger time."""

    repo_clone_url: str
    repo_full_name: str
    commit_sha: str
    workflow_run_id: int
    workflow_name: str
    branch: str
    failed_tests: List[FailedTest] = field(default_factory=list)
    triggered_at: str = field(default_factory=_utc_now_iso)

    @classmethod
    def from_payload(cls, payload: WebhookPayload) -> "FailureContext":
        return cls(
            repo_clone_url=payload.repo_clone_url,
            repo_full_name=payload.repo_full_name,
            commit_sha=payload.head_sha,
            workflow_run_id=payload.workflow_run_id,
            workflow_name=payload.workflow_name,
            branch=payload.branch,
        )


@dataclass
class SingleRunResult:
    """Result of one execution of the test command inside the stress loop."""

    index: int
    exit_code: int
    duration_sec: float
    log_excerpt: str  # tail of the run's output, truncated
    timed_out: bool = False


@dataclass
class StressResult:
    """Aggregate of a stress-loop run."""

    total: int
    failures: int
    passes: int
    runs: List[SingleRunResult]
    first_failure_log: str
    representative_stack_trace: str

    @property
    def flakiness_ratio(self) -> float:
        return (self.failures / self.total) if self.total else 0.0

    @property
    def verdict(self) -> str:
        if self.failures == 0:
            return "stable"
        if self.failures == self.total:
            return "consistently_failing"
        return "flaky"


@dataclass
class GitAutopsyReport:
    """Root-cause context gathered from git and the codebase."""

    test_file_path: str
    test_file_content: str
    impl_file_paths: List[str]
    impl_file_contents: List[str]
    recent_commits: List[dict]  # [{sha, author, date, subject, diff}]
    blame_snippet: str
    notes: str = ""


@dataclass
class PatchResult:
    """The LLM's proposed fix, ready to be applied."""

    patch_diff: str
    explanation: str
    root_cause: str
    affected_files: List[str]
    confidence: str = "medium"  # low | medium | high

    def is_empty(self) -> bool:
        return not self.patch_diff or not self.patch_diff.strip()


@dataclass
class VerifyResult:
    """Outcome of re-running the stress loop with the patch applied."""

    passed: bool
    failures_before: int
    failures_after: int
    runs: int


@dataclass
class PRTarget:
    """Where and how to publish the self-healing PR."""

    repo_full_name: str
    head_branch: str
    base_branch: str
    commit_sha: str
    title: str
    body: str
    patch_diff: str


@dataclass
class AutopsyReport:
    """The full, human-readable record written into the PR body."""

    repo_full_name: str
    commit_sha: str
    test_name: str
    verdict: str
    failures_before: int
    failures_after: int
    stress_runs: int
    verify_runs: int
    root_cause: str
    explanation: str
    affected_files: List[str]
    created_at: str = field(default_factory=_utc_now_iso)

    def to_markdown(self) -> str:
        """Render the autopsy as Markdown for the PR description."""
        lines = [
            "# 🩺 Flaky Test Autopsy Report",
            "",
            f"- **Repository:** `{self.repo_full_name}`",
            f"- **Commit:** `{self.commit_sha}`",
            f"- **Test:** `{self.test_name}`",
            f"- **Verdict:** `{self.verdict}` "
            f"({self.failures_before}/{self.stress_runs} failures before fix → "
            f"{self.failures_after}/{self.verify_runs} after)",
            f"- **Generated:** {self.created_at}",
            "",
            "## Root cause",
            "",
            self.root_cause or "_No root cause identified._",
            "",
            "## Proposed fix",
            "",
            self.explanation or "_No explanation provided._",
            "",
            "## Affected files",
            "",
        ]
        if self.affected_files:
            lines.extend(f"- `{f}`" for f in self.affected_files)
        else:
            lines.append("_None._")
        lines.extend(["", "---", "_Generated by the Flaky Test Autopsy Agent._"])
        return "\n".join(lines)
