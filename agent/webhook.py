"""FastAPI webhook receiver for GitHub ``workflow_run`` events.

This is the entry point described in Step 1 of the implementation guide.
The receiver validates the event, extracts the failure context, and dispatches
the autopsy pipeline asynchronously so GitHub's webhook timeout (10s) is never
breached.

Run with::

    uvicorn agent.webhook:app --host 0.0.0.0 --port 8080

For local testing without spinning a server see :func:`handle_event`.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from agent.config import AgentConfig, load_config
from agent.models import WebhookPayload
from agent.orchestrator import run_autopsy

log = logging.getLogger("flaky.webhook")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Attach config + background task queue to app state on startup.

    Replaces the deprecated ``@app.on_event("startup")`` handler. If a config
    was already attached (by :func:`create_app` in tests) we keep it.
    """
    if not hasattr(app.state, "config"):
        app.state.config = load_config()
    if not hasattr(app.state, "background_tasks"):
        app.state.background_tasks = BackgroundTasks()
    yield


app = FastAPI(
    title="Flaky Test Autopsy Agent",
    description="Receives GitHub workflow_run webhooks and dispatches the autopsy pipeline.",
    version="0.1.0",
    lifespan=lifespan,
)


def _verify_signature(payload_body: bytes, signature_header: Optional[str], secret: str) -> bool:
    """Constant-time HMAC-SHA256 verification of the GitHub webhook signature.

    GitHub sends ``X-Hub-Signature-256: sha256=<hex>``. We never log the
    secret or the raw body on a mismatch.
    """
    if not signature_header or not secret:
        return False
    import hashlib
    import hmac

    expected = "sha256=" + hmac.new(secret.encode(), payload_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


@app.get("/healthz")
async def healthz() -> dict:
    """Liveness probe for load balancers / Kubernetes."""
    return {"status": "ok"}


@app.post("/github-webhook")
async def handle_github_webhook(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(None, alias="X-Hub-Signature-256"),
    x_github_event: Optional[str] = Header(None, alias="X-GitHub-Event"),
) -> dict:
    """Receive and dispatch a GitHub webhook."""
    raw_body = await request.body()
    cfg: AgentConfig = app.state.config  # type: ignore[attr-defined]

    # Optional signature verification. Skipped only when no secret is configured
    # (e.g. local dev). In production ALWAYS set FLAKY_WEBHOOK_SECRET.
    secret = cfg.webhook_secret
    if secret:
        if not _verify_signature(raw_body, x_hub_signature_256, secret):
            log.warning("Webhook signature verification failed")
            raise HTTPException(status_code=401, detail="invalid signature")

    if x_github_event != "workflow_run":
        return {"status": "ignored", "reason": f"event={x_github_event}"}

    payload = await request.json()
    return await handle_event(payload, cfg)


async def handle_event(payload: dict[str, Any], cfg: AgentConfig) -> dict:
    """Pure-Python handler used by both the FastAPI route and unit tests.

    Returns a small JSON dict describing what happened. The actual autopsy
    runs in a background task so we never block the webhook response.
    """
    parsed = WebhookPayload.from_github_event(payload)
    if parsed is None:
        log.info("Event is not a failed workflow_run; ignoring")
        return {"status": "ignored", "reason": "not a failed workflow_run"}

    log.info(
        "Dispatching autopsy for repo=%s sha=%s run_id=%s",
        parsed.repo_full_name, parsed.head_sha, parsed.workflow_run_id,
    )

    if cfg.dry_run:
        log.warning("DRY_RUN=1 -- pipeline will not execute side effects")
        return {
            "status": "dry_run",
            "repo": parsed.repo_full_name,
            "sha": parsed.head_sha,
            "run_id": parsed.workflow_run_id,
        }

    # Background dispatch. FastAPI's BackgroundTasks is preferred in production;
    # for tests callers invoke run_autopsy directly.
    bt: BackgroundTasks = app.state.background_tasks  # type: ignore[attr-defined]
    bt.add_task(_dispatch, parsed, cfg)
    return {
        "status": "dispatched",
        "repo": parsed.repo_full_name,
        "sha": parsed.head_sha,
        "run_id": parsed.workflow_run_id,
    }


def _dispatch(payload: WebhookPayload, cfg: AgentConfig) -> None:
    """Synchronous wrapper used by the background task runner."""
    import asyncio

    from agent.models import FailureContext

    ctx = FailureContext.from_payload(payload)
    if not ctx.failed_tests and cfg.github_repo is None:
        cfg.github_repo = payload.repo_full_name
    if not ctx.failed_tests:
        try:
            from agent.github_pr import fetch_failed_tests
            ctx.failed_tests = fetch_failed_tests(cfg, payload.repo_full_name, payload.workflow_run_id)
        except Exception:
            log.exception("Failed to fetch failed tests for run_id=%s", payload.workflow_run_id)
    try:
        asyncio.run(run_autopsy(ctx, cfg))
    except Exception:  # pragma: no cover - background failures are logged
        log.exception("Autopsy pipeline crashed for run_id=%s", payload.workflow_run_id)


def create_app(cfg: Optional[AgentConfig] = None) -> FastAPI:
    """Factory used by tests and uvicorn workers to build a configured app."""
    app.state.config = cfg or load_config()
    app.state.background_tasks = BackgroundTasks()
    return app
