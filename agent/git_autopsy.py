"""Git autopsy: gather the root-cause context an LLM needs to write a fix.

Given a failing test, this module answers four questions that a human SRE
would ask before writing a patch:

1. What does the test actually do?              -> read the test file
2. What does the production code it exercises do? -> read the implementation
3. What changed recently that might have broken it? -> ``git log`` on both
4. Who last touched the suspect line, and when?  -> ``git blame``

All shell access goes through :class:`agent.sandbox.LocalSandbox`-style
``git`` calls so the autopsy works the same in the Docker and local backends.
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import List, Optional

from agent.models import FailedTest, GitAutopsyReport

log = logging.getLogger("flaky.git_autopsy")


# Limits chosen so the combined prompt stays well under typical context limits
# even for large files. Tunable via env if needed in a later revision.
MAX_FILE_BYTES = 16_000
MAX_COMMITS = 5
MAX_BLAME_LINES = 60

_TEST_FILE_CANDIDATES = re.compile(
    r"test[_/].*\.py$|.*\.test\.(js|ts)$|.*\.spec\.(js|ts)$|.*_test\.go$",
    re.IGNORECASE,
)


def _git(repo_dir: Path, *args: str, timeout: int = 60) -> str:
    """Run a git command inside ``repo_dir`` and return its stdout."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.stdout if proc.returncode == 0 else proc.stderr
    except subprocess.TimeoutExpired:
        return ""


def _truncate(text: str, limit: int = MAX_FILE_BYTES) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... (truncated)\n"


def guess_test_file(repo_dir: Path, test: FailedTest) -> Optional[str]:
    """Best-effort guess at the on-disk path of ``test.test_file``.

    If the test already carries a path we verify it exists; otherwise we scan
    the repo for a file whose name matches the test name.
    """
    if test.test_file:
        candidate = repo_dir / test.test_file
        if candidate.exists():
            return test.test_file
    # Heuristic: take the last path-ish segment of the test name and look for it.
    needle = test.name.split(".")[-1].split("::")[0]
    matches: List[str] = []
    for path in repo_dir.rglob("*"):
        if path.is_file() and _TEST_FILE_CANDIDATES.search(path.name):
            if needle.lower() in path.name.lower() or needle.lower() in str(path).lower():
                matches.append(str(path.relative_to(repo_dir)))
    return matches[0] if matches else None


def read_file(repo_dir: Path, rel_path: str) -> str:
    """Read a repo file, truncated to ``MAX_FILE_BYTES``."""
    full = repo_dir / rel_path
    try:
        text = full.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"<could not read {rel_path}: {exc}>"
    return _truncate(text)


def recent_commits(repo_dir: Path, paths: List[str], n: int = MAX_COMMITS) -> List[dict]:
    """Return the last ``n`` commits touching ``paths`` with their diffs."""
    if not paths:
        return []
    args = ["log", f"-n{n}", "--pretty=format:%H|%an|%ad|%s", "--date=short"]
    out = _git(repo_dir, *args, "--", *paths)
    commits: List[dict] = []
    for line in out.splitlines():
        parts = line.split("|", 3)
        if len(parts) != 4:
            continue
        sha, author, date, subject = parts
        diff = _git(repo_dir, "show", "--no-color", "--stat", sha, "--", *paths)
        commits.append(
            {"sha": sha, "author": author, "date": date, "subject": subject, "diff": diff[:4000]}
        )
    return commits


def blame_snippet(repo_dir: Path, rel_path: str, lines: int = MAX_BLAME_LINES) -> str:
    """Return a short ``git blame`` excerpt for the file."""
    out = _git(repo_dir, "blame", "-L", f"1,{lines}", "--line-porcelain", rel_path)
    # Reduce noise: keep only author/date/summary lines + the source line.
    rendered: List[str] = []
    for chunk in out.split("\t"):
        for line in chunk.splitlines():
            if line.startswith(("author ", "author-mail ", "author-time ", "summary ")):
                rendered.append(line)
    return "\n".join(rendered[:120])


def collect_impl_files(repo_dir: Path, test_content: str) -> List[str]:
    """Guess which production files the test imports and locate them.

    We look for ``import``/``require``/``from`` statements that reference a
    local module, then resolve them against the repo root. This is deliberately
    conservative: false negatives (missed files) are fine, false positives
    (random files) waste prompt tokens.
    """
    impl: List[str] = []
    # Two flavours of import we care about:
    #   - JS/TS dynamic imports with a quoted relative path: from './lib/foo'
    #   - Python dotted module paths: from src.mathy import add / import src.mathy
    # Stdlib / third-party imports (os, requests, ...) simply won't resolve to
    # a file under repo_dir, so the existence check filters them for free.
    rel_patterns = [
        re.compile(r"""(?:from|import)\s+['"](\.{1,2}/[^'"]+)['"]"""),
        re.compile(r"""require\(['"](\.{1,2}/[^'"]+)['"]\)"""),
    ]
    dotted_patterns = [
        re.compile(r"""(?:from|import)\s+([a-zA-Z_][\w.]*)\s+import"""),
        re.compile(r"""^\s*import\s+([a-zA-Z_][\w.]*)""", re.MULTILINE),
    ]

    def _candidates_for(base: str) -> List[str]:
        if base.startswith("."):
            # relative path-style (JS): try with common extensions / index files
            return [base, base + ".py", base + ".js", base + ".ts",
                    base + "/index.js", base + "/index.ts"]
        # dotted module path (Python): a.b.c -> a/b/c
        rel = base.replace(".", "/")
        return [rel + ".py", rel + "/__init__.py", rel + ".js", rel + ".ts"]

    seen = set()
    for pat in rel_patterns + dotted_patterns:
        for m in pat.findall(test_content):
            for cand in _candidates_for(m):
                full = (repo_dir / cand).resolve()
                try:
                    rel = full.relative_to(repo_dir.resolve())
                except ValueError:
                    continue
                if full.exists() and str(rel) not in seen:
                    seen.add(str(rel))
                    impl.append(str(rel))
                    break
    return impl[:5]  # cap to keep the prompt small


def perform_autopsy(repo_dir: Path, test: FailedTest) -> GitAutopsyReport:
    """Gather everything the LLM needs to write a patch for ``test``."""
    test_rel = guess_test_file(repo_dir, test) or test.test_file or ""
    if test_rel:
        test_content = read_file(repo_dir, test_rel)
    else:
        test_content = "<test file could not be located>"

    impl_files = collect_impl_files(repo_dir, test_content)
    impl_contents = [read_file(repo_dir, p) for p in impl_files]

    paths_for_history = [p for p in [test_rel, *impl_files] if p]
    commits = recent_commits(repo_dir, paths_for_history)
    blame = blame_snippet(repo_dir, test_rel) if test_rel else ""

    log.info(
        "Autopsy collected: test=%s impl_files=%d commits=%d blame_lines=%d",
        test_rel, len(impl_files), len(commits), len(blame.splitlines()),
    )

    return GitAutopsyReport(
        test_file_path=test_rel,
        test_file_content=test_content,
        impl_file_paths=impl_files,
        impl_file_contents=impl_contents,
        recent_commits=commits,
        blame_snippet=blame,
        notes=(
            "Impl files were inferred from import statements in the test; "
            "if the root cause lives elsewhere, expand the search manually."
        ),
    )
