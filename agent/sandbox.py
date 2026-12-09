"""Isolated execution sandbox for reproducing flaky tests.

Two backends are supported:

* ``DockerSandbox`` -- spins up an ephemeral container (the default, and what
  the implementation guide describes). The host stays clean; a malicious or
  broken test cannot compromise it.
* ``LocalSandbox`` -- runs commands in a throwaway working directory on the
  host. Used by the in-repo GitHub Action (where the runner itself is already
  an ephemeral VM) and by the unit tests.

Both backends implement :meth:`Sandbox.run` and :meth:`Sandbox.clone_repo`
with the same contract, so the rest of the agent is backend-agnostic.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

from agent.config import AgentConfig

log = logging.getLogger("flaky.sandbox")


@dataclass
class CommandResult:
    """Result of running a single command in the sandbox."""

    exit_code: int
    stdout: str
    stderr: str
    duration_sec: float
    timed_out: bool = False

    @property
    def combined(self) -> str:
        return f"{self.stdout}\n{self.stderr}".strip()


class Sandbox(Protocol):
    """Backend-agnostic interface used by the rest of the agent."""

    def clone_repo(self, repo_url: str, commit_sha: str) -> Path:
        """Clone ``repo_url`` and check out ``commit_sha``; return the path."""

    def run(self, command: str, *, cwd: Path, timeout_sec: int) -> CommandResult:
        """Run ``command`` inside the sandbox; return its result."""

    def cleanup(self) -> None:
        """Tear down the sandbox (container, workdir, etc)."""


class LocalSandbox:
    """Runs commands directly on the host in a per-run working directory.

    This is the default when ``FLAKY_USE_DOCKER=0`` (the in-CI mode) and in
    unit tests. It performs no isolation beyond a fresh directory.
    """

    def __init__(self, cfg: AgentConfig) -> None:
        self.cfg = cfg
        self.workdir = cfg.workdir / f"sandbox-{os.getpid()}-{int(time.time())}"
        self.workdir.mkdir(parents=True, exist_ok=True)

    def clone_repo(self, repo_url: str, commit_sha: str) -> Path:
        repo_dir = self.workdir / "repo"
        log.info("Cloning %s @ %s into %s", repo_url, commit_sha, repo_dir)
        self._run_host(["git", "clone", "--quiet", repo_url, str(repo_dir)], timeout_sec=600)
        self._run_host(["git", "-C", str(repo_dir), "checkout", "--quiet", commit_sha], timeout_sec=60)
        return repo_dir

    def run(self, command: str, *, cwd: Path, timeout_sec: int) -> CommandResult:
        return self._run_host(["bash", "-lc", command], cwd=cwd, timeout_sec=timeout_sec)

    def cleanup(self) -> None:
        if self.workdir.exists():
            shutil.rmtree(self.workdir, ignore_errors=True)

    def _run_host(
        self,
        cmd: list[str],
        *,
        cwd: Optional[Path] = None,
        timeout_sec: int = 300,
    ) -> CommandResult:
        start = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd) if cwd else None,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            return CommandResult(
                exit_code=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                duration_sec=time.monotonic() - start,
            )
        except subprocess.TimeoutExpired as exc:
            return CommandResult(
                exit_code=124,
                stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
                stderr=(exc.stderr or "") if isinstance(exc.stderr, str) else "",
                duration_sec=time.monotonic() - start,
                timed_out=True,
            )


class DockerSandbox:
    """Ephemeral-container backend built on the Docker SDK for Python.

    Each ``run`` call may execute inside a freshly started container so that
    state never leaks between stress-loop iterations. The image, memory limit
    and CPU throttling come from :class:`AgentConfig`.
    """

    def __init__(self, cfg: AgentConfig) -> None:
        import docker  # imported lazily so tests don't require the SDK

        self.cfg = cfg
        self.client = docker.from_env()
        self.workdir = cfg.workdir / f"docker-{os.getpid()}-{int(time.time())}"
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._repo_dir: Optional[Path] = None

    def clone_repo(self, repo_url: str, commit_sha: str) -> Path:
        # We clone on the host then bind-mount, which avoids shipping a git
        # credential into the container image.
        repo_dir = self.workdir / "repo"
        LocalSandbox(self.cfg)._run_host(  # reuse host git
            ["git", "clone", "--quiet", repo_url, str(repo_dir)], timeout_sec=600
        )
        LocalSandbox(self.cfg)._run_host(
            ["git", "-C", str(repo_dir), "checkout", "--quiet", commit_sha], timeout_sec=60
        )
        self._repo_dir = repo_dir
        return repo_dir

    def run(self, command: str, *, cwd: Path, timeout_sec: int) -> CommandResult:
        if self._repo_dir is None:
            raise RuntimeError("clone_repo() must be called before run()")

        import docker  # local import

        mem_limit = self.cfg.memory_limit
        # Docker's CPU quota is in microseconds per 100ms period; 100000 = 1 CPU.
        cpu_quota = None
        if self.cfg.cpu_throttle_percent > 0:
            cpu_quota = max(1000, int(100000 * self.cfg.cpu_throttle_percent / 100))

        workdir = cwd.resolve()
        log.info("Running in container: image=%s workdir=%s", self.cfg.sandbox_image, workdir)
        start = time.monotonic()
        try:
            container = self.client.containers.run(
                self.cfg.sandbox_image,
                command=["bash", "-lc", command],
                detach=True,
                volumes={str(workdir): {"bind": "/workspace", "mode": "rw"}},
                working_dir="/workspace",
                mem_limit=mem_limit,
                cpu_quota=cpu_quota,
                network_mode="bridge",
                stderr=True,
                stdout=True,
            )
            try:
                exit_info = container.wait(timeout=timeout_sec)
                exit_code = int(exit_info.get("StatusCode", -1)) if isinstance(exit_info, dict) else -1
                logs = container.logs().decode("utf-8", errors="replace")
                timed_out = False
            except Exception:
                container.kill()
                logs = container.logs().decode("utf-8", errors="replace")
                exit_code = 124
                timed_out = True
            container.remove(force=True)
        except docker.errors.APIError as exc:
            return CommandResult(-1, "", str(exc), time.monotonic() - start)

        # Docker combines stdout+stderr when stderr=True; split is impossible,
        # so we put everything in stdout and leave stderr empty.
        return CommandResult(
            exit_code=exit_code,
            stdout=logs,
            stderr="",
            duration_sec=time.monotonic() - start,
            timed_out=timed_out,
        )

    def cleanup(self) -> None:
        if self.workdir.exists():
            shutil.rmtree(self.workdir, ignore_errors=True)


def make_sandbox(cfg: AgentConfig) -> Sandbox:
    """Pick the right backend for the current config."""
    if cfg.use_docker:
        try:
            return DockerSandbox(cfg)
        except Exception as exc:  # pragma: no cover - depends on docker daemon
            log.warning("Docker unavailable (%s); falling back to LocalSandbox", exc)
    return LocalSandbox(cfg)
