"""Tests for :mod:`agent.git_autopsy`."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agent.git_autopsy import (
    blame_snippet,
    collect_impl_files,
    guess_test_file,
    perform_autopsy,
    read_file,
    recent_commits,
)
from agent.models import FailedTest


def _init_repo(repo_dir: Path) -> None:
    """Create a tiny git repo with a test file + impl file + one commit."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "GIT_AUTHOR_NAME": "tester", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "tester", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo_dir)], check=True, env=env)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "tester"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "t@t"], check=True)

    impl = repo_dir / "src" / "mathy.py"
    impl.parent.mkdir(parents=True, exist_ok=True)
    impl.write_text("def add(a, b):\n    return a + b\n")
    test = repo_dir / "tests" / "test_mathy.py"
    test.parent.mkdir(parents=True, exist_ok=True)
    test.write_text(
        "from src.mathy import add\n\n"
        "def test_add():\n    assert add(1, 2) == 3\n"
    )
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "init"], check=True, env=env)


def test_read_file_truncates(tmp_path):
    f = tmp_path / "big.txt"
    f.write_text("x" * 20000)
    text = read_file(tmp_path, "big.txt")
    assert "(truncated)" in text
    assert len(text) < 20000


def test_read_file_missing(tmp_path):
    text = read_file(tmp_path, "nope.py")
    assert "could not read" in text


def test_guess_test_file_by_path(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("")
    t = FailedTest(name="x", test_command="pytest", test_file="tests/test_x.py")
    assert guess_test_file(tmp_path, t) == "tests/test_x.py"


def test_guess_test_file_by_name_scan(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_mathy.py").write_text("")
    t = FailedTest(name="test_mathy", test_command="pytest", test_file=None)
    found = guess_test_file(tmp_path, t)
    assert found is not None
    assert "test_mathy" in found


def test_collect_impl_files_finds_python_import(tmp_path):
    src = tmp_path / "src" / "mathy.py"
    src.parent.mkdir(parents=True)
    src.write_text("def add(): pass")
    test_content = "from src.mathy import add\n"
    impl = collect_impl_files(tmp_path, test_content)
    assert any("mathy.py" in p for p in impl)


def test_collect_impl_files_finds_js_require(tmp_path):
    impl = tmp_path / "lib" / "foo.js"
    impl.parent.mkdir(parents=True)
    impl.write_text("module.exports = 1")
    test_content = "const foo = require('./lib/foo');\n"
    found = collect_impl_files(tmp_path, test_content)
    assert any("foo.js" in p for p in found)


def test_recent_commits_returns_history(tmp_path):
    _init_repo(tmp_path)
    commits = recent_commits(tmp_path, ["tests/test_mathy.py", "src/mathy.py"])
    assert len(commits) >= 1
    assert commits[0]["subject"] == "init"
    assert commits[0]["author"] == "tester"


def test_blame_snippet_returns_author(tmp_path):
    _init_repo(tmp_path)
    blame = blame_snippet(tmp_path, "tests/test_mathy.py")
    assert "tester" in blame or "t@t" in blame


def test_perform_autopsy_assembles_full_report(tmp_path):
    _init_repo(tmp_path)
    t = FailedTest(
        name="test_mathy",
        test_command="pytest tests/test_mathy.py",
        test_file="tests/test_mathy.py",
    )
    report = perform_autopsy(tmp_path, t)
    assert report.test_file_path == "tests/test_mathy.py"
    assert "def test_add" in report.test_file_content
    assert any("mathy.py" in p for p in report.impl_file_paths)
    assert len(report.recent_commits) >= 1
