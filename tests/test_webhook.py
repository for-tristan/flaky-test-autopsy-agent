"""Tests for :mod:`agent.webhook` (event filtering + dispatch, no real server)."""
from __future__ import annotations

import pytest

from agent.config import AgentConfig
from agent.models import WebhookPayload
from agent.webhook import handle_event


def _payload(**overrides):
    base = {
        "action": "completed",
        "repository": {
            "clone_url": "https://github.com/o/r.git",
            "full_name": "o/r",
        },
        "workflow_run": {
            "id": 123, "name": "CI", "head_sha": "abc123",
            "head_branch": "main", "conclusion": "failure",
        },
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_handle_event_ignores_non_failure():
    cfg = AgentConfig(dry_run=True)
    payload = _payload(
        workflow_run={
            "id": 123, "name": "CI", "head_sha": "abc",
            "head_branch": "main", "conclusion": "success",
        }
    )
    result = await handle_event(payload, cfg)
    assert result["status"] == "ignored"


@pytest.mark.asyncio
async def test_handle_event_dry_run_returns_status():
    cfg = AgentConfig(dry_run=True)
    result = await handle_event(_payload(), cfg)
    assert result["status"] == "dry_run"
    assert result["repo"] == "o/r"
    assert result["sha"] == "abc123"
    assert result["run_id"] == 123


def test_webhook_payload_round_trip():
    parsed = WebhookPayload.from_github_event(_payload())
    assert parsed is not None
    assert parsed.repo_full_name == "o/r"
    assert parsed.conclusion == "failure"
