"""Configuration loading for the Flaky Test Autopsy Agent.

All runtime knobs (run counts, timeouts, model choice, GitHub credentials)
live here so the rest of the codebase takes a single :class:`AgentConfig`
object instead of reaching into environment variables directly.

Configuration is resolved with this precedence (highest first):
    1. Explicit arguments passed to :func:`load_config`
    2. Process environment variables (``FLAKY_*``)
    3. A ``.env`` file in the working directory, if present
    4. Built-in defaults

Secrets (GitHub token, LLM API key) are read from the environment only.
They are never written to disk and never logged.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:  # python-dotenv is optional at runtime; tests run without it
    from dotenv import load_dotenv  # type: ignore
except Exception:  # pragma: no cover - dotenv not installed in unit tests
    def load_dotenv(*_args, **_kwargs):  # type: ignore
        return False


DEFAULT_RUNS = 50
DEFAULT_VERIFY_RUNS = 50
DEFAULT_PER_RUN_TIMEOUT_SEC = 300
DEFAULT_JITTER_MAX_SEC = 2
DEFAULT_CPU_THROTTLE_PERCENT = 0  # 0 = no throttling
DEFAULT_MEMORY_LIMIT = "2g"
DEFAULT_SANDBOX_IMAGE = "node:18-alpine"


@dataclass
class AgentConfig:
    """Resolved configuration for a single autopsy run.

    Attributes mirror the documented environment variables below. The object
    is intentionally a plain dataclass (not Pydantic) so it can be constructed
    trivially in tests without extra dependencies.
    """

    # Stress-loop tuning
    stress_runs: int = DEFAULT_RUNS
    verify_runs: int = DEFAULT_VERIFY_RUNS
    per_run_timeout_sec: int = DEFAULT_PER_RUN_TIMEOUT_SEC
    jitter_max_sec: int = DEFAULT_JITTER_MAX_SEC

    # Sandbox
    sandbox_image: str = DEFAULT_SANDBOX_IMAGE
    memory_limit: str = DEFAULT_MEMORY_LIMIT
    cpu_throttle_percent: int = DEFAULT_CPU_THROTTLE_PERCENT
    use_docker: bool = True  # False => run commands locally (CI mode)

    # LLM
    llm_model: str = "claude-3-5-sonnet-20241022"
    llm_api_key: Optional[str] = None
    llm_base_url: Optional[str] = None
    llm_max_tokens: int = 4096
    llm_temperature: float = 0.2

    # GitHub
    github_token: Optional[str] = None
    github_api_url: str = "https://api.github.com"
    github_repo: Optional[str] = None  # "owner/name" -- set when known
    pr_base_branch: str = "main"
    pr_branch_prefix: str = "flaky-autopsy"
    webhook_secret: Optional[str] = None

    # Workspace
    workdir: Path = field(default_factory=lambda: Path("/tmp/flaky-autopsy"))
    dry_run: bool = False
    open_pr: bool = True

    # --- Derived helpers -------------------------------------------------
    def is_flaky(self, failures: int, total: Optional[int] = None) -> bool:
        """Return True when ``failures`` indicates intermittent (flaky) behaviour.

        0 failures    -> not failing (or fixed)
        all failures  -> consistently failing -> environmental/real bug, not flaky
        in between    -> flaky

        ``total`` defaults to :attr:`stress_runs`; pass the actual run count so
        the classification stays correct regardless of how many runs executed.
        """
        if total is None:
            total = self.stress_runs
        return 0 < failures < total

    def needs_docker(self) -> bool:
        return self.use_docker

    def effective_token(self) -> Optional[str]:
        """Return the GitHub token if any is configured."""
        return self.github_token


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_config(
    *,
    env_file: Optional[Path] = None,
    **overrides,
) -> AgentConfig:
    """Build an :class:`AgentConfig` from environment + overrides.

    ``overrides`` may include any field name on :class:`AgentConfig`; values
    take precedence over environment variables.
    """
    if env_file is not None:
        load_dotenv(env_file)
    else:
        load_dotenv()  # no-op if no .env present

    cfg = AgentConfig(
        stress_runs=_env_int("FLAKY_STRESS_RUNS", DEFAULT_RUNS),
        verify_runs=_env_int("FLAKY_VERIFY_RUNS", DEFAULT_VERIFY_RUNS),
        per_run_timeout_sec=_env_int("FLAKY_PER_RUN_TIMEOUT_SEC", DEFAULT_PER_RUN_TIMEOUT_SEC),
        jitter_max_sec=_env_int("FLAKY_JITTER_MAX_SEC", DEFAULT_JITTER_MAX_SEC),
        sandbox_image=os.environ.get("FLAKY_SANDBOX_IMAGE", DEFAULT_SANDBOX_IMAGE),
        memory_limit=os.environ.get("FLAKY_MEMORY_LIMIT", DEFAULT_MEMORY_LIMIT),
        cpu_throttle_percent=_env_int("FLAKY_CPU_THROTTLE_PERCENT", DEFAULT_CPU_THROTTLE_PERCENT),
        use_docker=_env_bool("FLAKY_USE_DOCKER", True),
        llm_model=os.environ.get("FLAKY_LLM_MODEL", "claude-3-5-sonnet-20241022"),
        llm_api_key=os.environ.get("LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"),
        llm_base_url=os.environ.get("LLM_BASE_URL"),
        llm_max_tokens=_env_int("FLAKY_LLM_MAX_TOKENS", 4096),
        llm_temperature=float(os.environ.get("FLAKY_LLM_TEMPERATURE", "0.2") or 0.2),
        github_token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"),
        github_api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        github_repo=os.environ.get("GITHUB_REPOSITORY"),
        pr_base_branch=os.environ.get("FLAKY_PR_BASE_BRANCH", "main"),
        pr_branch_prefix=os.environ.get("FLAKY_PR_BRANCH_PREFIX", "flaky-autopsy"),
        webhook_secret=os.environ.get("FLAKY_WEBHOOK_SECRET"),
        workdir=Path(os.environ.get("FLAKY_WORKDIR", tempfile.gettempdir() + "/flaky-autopsy")),
        dry_run=_env_bool("FLAKY_DRY_RUN", False),
        open_pr=_env_bool("FLAKY_OPEN_PR", True),
    )

    for key, value in overrides.items():
        if not hasattr(cfg, key):
            raise TypeError(f"Unknown config field: {key!r}")
        setattr(cfg, key, value)

    return cfg
