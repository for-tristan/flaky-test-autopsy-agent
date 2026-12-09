"""Tests for :mod:`agent.config`."""
from __future__ import annotations

import os

from agent.config import AgentConfig, load_config


def test_defaults_are_sensible():
    cfg = AgentConfig()
    assert cfg.stress_runs == 50
    assert cfg.verify_runs == 50
    assert cfg.jitter_max_sec == 2
    assert cfg.use_docker is True
    assert cfg.dry_run is False


def test_is_flaky_classification():
    cfg = AgentConfig(stress_runs=50)
    assert cfg.is_flaky(0) is False
    assert cfg.is_flaky(50) is False
    assert cfg.is_flaky(1) is True
    assert cfg.is_flaky(49) is True
    assert cfg.is_flaky(25) is True


def test_load_config_reads_env(monkeypatch):
    monkeypatch.setenv("FLAKY_STRESS_RUNS", "20")
    monkeypatch.setenv("FLAKY_VERIFY_RUNS", "30")
    monkeypatch.setenv("FLAKY_USE_DOCKER", "0")
    monkeypatch.setenv("FLAKY_DRY_RUN", "1")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test_dummy_value_for_unit_test")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-dummy")
    cfg = load_config()
    assert cfg.stress_runs == 20
    assert cfg.verify_runs == 30
    assert cfg.use_docker is False
    assert cfg.dry_run is True
    assert cfg.github_token == "ghp_test_dummy_value_for_unit_test"
    assert cfg.llm_api_key == "sk-test-dummy"


def test_load_config_overrides_take_precedence(monkeypatch):
    monkeypatch.setenv("FLAKY_STRESS_RUNS", "20")
    cfg = load_config(stress_runs=99)
    assert cfg.stress_runs == 99


def test_load_config_rejects_unknown_override():
    try:
        load_config(does_not_exist=1)
    except TypeError:
        return
    raise AssertionError("expected TypeError for unknown field")


def test_load_config_bad_env_int_falls_back(monkeypatch):
    monkeypatch.setenv("FLAKY_STRESS_RUNS", "not-a-number")
    cfg = load_config()
    assert cfg.stress_runs == 50  # default
