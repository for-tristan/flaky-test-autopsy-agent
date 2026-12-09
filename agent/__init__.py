"""Flaky Test Autopsy Agent.

An autonomous agent that catches intermittent CI/CD failures, reproduces them
under stress, performs a root-cause autopsy, generates a verified patch, and
opens a self-healing Pull Request.

Public entry points:
    - :func:`agent.orchestrator.run_autopsy`  -- full pipeline
    - :func:`agent.cli.main`                  -- command line interface
"""

from agent.config import AgentConfig, load_config
from agent.orchestrator import run_autopsy

__all__ = ["AgentConfig", "load_config", "run_autopsy"]
__version__ = "0.1.0"
