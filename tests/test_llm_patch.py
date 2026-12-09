"""Tests for :mod:`agent.llm_patch` (prompt building + JSON parsing + apply)."""
from __future__ import annotations

import json
from pathlib import Path

from agent.config import AgentConfig
from agent.llm_patch import (
    StubLLMClient,
    apply_patch,
    build_user_prompt,
    generate_patch,
    parse_llm_response,
    SYSTEM_PROMPT,
)
from agent.models import GitAutopsyReport, SingleRunResult, StressResult


def _stress(failures: int = 8, total: int = 50) -> StressResult:
    runs = [
        SingleRunResult(index=i, exit_code=1 if i < failures else 0,
                        duration_sec=0.1, log_excerpt="Traceback (most recent call last):\nAssertionError")
        for i in range(total)
    ]
    return StressResult(
        total=total, failures=failures, passes=total - failures, runs=runs,
        first_failure_log="tb", representative_stack_trace="Traceback\nAssertionError",
    )


def _autopsy() -> GitAutopsyReport:
    return GitAutopsyReport(
        test_file_path="tests/test_x.py",
        test_file_content="def test_x(): assert 1",
        impl_file_paths=["src/x.py"],
        impl_file_contents=["def f(): return 1"],
        recent_commits=[{"sha": "abc", "author": "alice", "date": "2026-01-01",
                         "subject": "feat", "diff": "+x"}],
        blame_snippet="author alice",
    )


def test_build_user_prompt_includes_all_sections():
    prompt = build_user_prompt("test_x", _stress(), _autopsy())
    assert "test_x" in prompt
    assert "8/50" in prompt
    assert "tests/test_x.py" in prompt
    assert "src/x.py" in prompt
    assert "alice" in prompt
    assert "author alice" in prompt


def test_system_prompt_mentions_json_schema_and_root_causes():
    assert "JSON" in SYSTEM_PROMPT
    assert "root_cause" in SYSTEM_PROMPT
    assert "await" in SYSTEM_PROMPT
    assert "git apply" in SYSTEM_PROMPT


def test_parse_llm_response_clean_json():
    raw = json.dumps({
        "root_cause": "missing await",
        "explanation": "added await",
        "affected_files": ["a.py"],
        "confidence": "high",
        "patch_diff": "--- a/a.py\n+++ b/a.py\n@@\n-x\n+x",
    })
    res = parse_llm_response(raw)
    assert res.root_cause == "missing await"
    assert res.confidence == "high"
    assert res.affected_files == ["a.py"]
    assert "added await" in res.patch_diff is False or "added await" == res.explanation


def test_parse_llm_response_with_fence_wrapping():
    raw = 'Here is the patch:\n```json\n{"root_cause":"r","explanation":"e","affected_files":[],"confidence":"low","patch_diff":""}\n```\nDone.'
    res = parse_llm_response(raw)
    assert res.root_cause == "r"
    assert res.is_empty() is True


def test_parse_llm_response_strips_inner_diff_fence():
    raw = json.dumps({
        "root_cause": "r", "explanation": "e", "affected_files": ["a.py"],
        "confidence": "medium",
        "patch_diff": "```diff\n--- a/a.py\n+++ b/a.py\n@@\n-x\n+x\n```",
    })
    res = parse_llm_response(raw)
    assert res.patch_diff.startswith("--- a/a.py")
    assert "```" not in res.patch_diff


def test_parse_llm_response_unparseable_returns_low_confidence():
    res = parse_llm_response("this is not json at all")
    assert res.confidence == "low"
    assert res.root_cause == "unparseable"
    assert res.is_empty()


def test_generate_patch_with_stub_client():
    cfg = AgentConfig(dry_run=True)
    res = generate_patch("test_x", _stress(), _autopsy(), cfg, StubLLMClient())
    assert res.confidence == "low"
    assert res.is_empty()


def test_apply_patch_rejects_empty(tmp_path):
    assert apply_patch(tmp_path, "") is False
    assert apply_patch(tmp_path, "   ") is False


def test_apply_patch_applies_valid_diff(tmp_path):
    # Create a file, then apply a diff that adds a line.
    f = tmp_path / "a.py"
    f.write_text("x = 1\n")
    diff = "--- a/a.py\n+++ b/a.py\n@@ -1 +1,2 @@\n x = 1\n+y = 2\n"
    assert apply_patch(tmp_path, diff) is True
    assert "y = 2" in f.read_text()


def test_apply_patch_rejects_broken_diff(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("x = 1\n")
    # diff references a file that doesn't exist
    diff = "--- a/nonexistent.py\n+++ b/nonexistent.py\n@@ -1 +1 @@\n-x\n+y\n"
    assert apply_patch(tmp_path, diff) is False
    # original file untouched
    assert f.read_text() == "x = 1\n"
