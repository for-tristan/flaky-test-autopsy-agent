"""Tests for the data models in :mod:`agent.models`."""
from __future__ import annotations

from agent.models import (
    AutopsyReport,
    FailedTest,
    SingleRunResult,
    StressResult,
    WebhookPayload,
)


def _make_payload(**overrides):
    base = {
        "action": "completed",
        "repository": {
            "clone_url": "https://github.com/o/r.git",
            "full_name": "o/r",
        },
        "workflow_run": {
            "id": 123,
            "name": "CI",
            "head_sha": "abc123",
            "head_branch": "main",
            "conclusion": "failure",
        },
    }
    base.update(overrides)
    return base


def test_webhook_payload_parses_failed_workflow_run():
    parsed = WebhookPayload.from_github_event(_make_payload())
    assert parsed is not None
    assert parsed.repo_full_name == "o/r"
    assert parsed.head_sha == "abc123"
    assert parsed.workflow_run_id == 123


def test_webhook_payload_ignores_success():
    payload = _make_payload(
        workflow_run={
            "id": 123, "name": "CI", "head_sha": "abc",
            "head_branch": "main", "conclusion": "success",
        }
    )
    assert WebhookPayload.from_github_event(payload) is None


def test_webhook_payload_ignores_non_completed_action():
    assert WebhookPayload.from_github_event(_make_payload(action="requested")) is None


def test_webhook_payload_ignores_non_workflow_event():
    assert WebhookPayload.from_github_event({"action": "completed"}) is None


def test_webhook_payload_tolerates_missing_id():
    payload = _make_payload(
        workflow_run={
            "name": "CI", "head_sha": "abc", "head_branch": "main",
            "conclusion": "failure",
        }
    )
    assert WebhookPayload.from_github_event(payload) is None


def test_stress_result_verdicts():
    def _result(failures: int, total: int = 50) -> StressResult:
        runs = [
            SingleRunResult(index=i, exit_code=1 if i < failures else 0,
                            duration_sec=0.1, log_excerpt="")
            for i in range(total)
        ]
        return StressResult(
            total=total, failures=failures, passes=total - failures,
            runs=runs, first_failure_log="", representative_stack_trace="",
        )

    assert _result(0).verdict == "stable"
    assert _result(50).verdict == "consistently_failing"
    assert _result(8).verdict == "flaky"
    assert _result(1).verdict == "flaky"
    assert _result(49).verdict == "flaky"


def test_stress_result_flakiness_ratio():
    r = StressResult(total=50, failures=8, passes=42, runs=[],
                     first_failure_log="", representative_stack_trace="")
    assert abs(r.flakiness_ratio - 0.16) < 1e-9


def test_autopsy_report_to_markdown_contains_key_fields():
    report = AutopsyReport(
        repo_full_name="o/r", commit_sha="abc123", test_name="test_x",
        verdict="flaky", failures_before=8, failures_after=0,
        stress_runs=50, verify_runs=50, root_cause="missing await",
        explanation="added await", affected_files=["a.py", "b.py"],
    )
    md = report.to_markdown()
    assert "Flaky Test Autopsy Report" in md
    assert "test_x" in md
    assert "missing await" in md
    assert "`a.py`" in md
    assert "`b.py`" in md


def test_failed_test_defaults():
    t = FailedTest(name="t", test_command="pytest x")
    assert t.runner == "unknown"
    assert t.test_file is None
