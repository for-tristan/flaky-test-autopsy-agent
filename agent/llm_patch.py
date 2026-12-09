"""LLM-driven patch generation.

The prompt engineering lives in :data:`SYSTEM_PROMPT` and :func:`build_user_prompt`.
We keep them here (rather than in a separate template file) so they are easy
to audit and version with the code.

A thin client abstraction (:class:`LLMClient`) lets us swap Anthropic / OpenAI
/ OpenAI-compatible endpoints without changing the orchestrator. In tests the
client is faked with :class:`StubLLMClient`.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Optional, Protocol

from agent.config import AgentConfig
from agent.models import GitAutopsyReport, PatchResult, StressResult

log = logging.getLogger("flaky.llm")


SYSTEM_PROMPT = """\
You are an expert software reliability engineer performing a flaky-test autopsy.

You will receive:
  1. The stress-loop result: how many times the test failed out of how many
     runs, plus a representative stack trace.
  2. The test file contents.
  3. The production code the test exercises.
  4. Recent git history (commits + diffs) for those files.
  5. A git blame excerpt of the test file.

Your job: identify the most likely ROOT CAUSE of the intermittent failure.
Common root causes for flaky tests include:
  - Missing `await` / un-awaited promises that resolve after the assertion.
  - Shared mutable state (module-level globals, in-memory caches, DB rows)
    that is not reset between tests or between stress-loop iterations.
  - Time-dependent assertions (clock mocking forgotten, timezone drift).
  - Order-dependent tests that pass only when run in a specific sequence.
  - Network/IO that should be mocked but leaks through.
  - Race conditions in the production code itself.

Then produce a MINIMAL, SAFE patch that fixes the root cause. The patch must:
  - Be a unified git diff applicable with `git apply`.
  - Touch only the files necessary to fix the root cause.
  - Not introduce new flakiness (no new unbounded waits, no new shared state).
  - Prefer adding proper cleanup (beforeEach / afterEach / setUp / tearDown)
    over weakening assertions.

Respond with a single JSON object matching this schema and nothing else:
{
  "root_cause": "<one or two paragraphs>",
  "explanation": "<what the patch changes and why it fixes the root cause>",
  "affected_files": ["path/to/file", ...],
  "confidence": "low" | "medium" | "high",
  "patch_diff": "<unified git diff>"
}

If you cannot determine a root cause with the provided context, set
`confidence` to "low" and return an empty `patch_diff`. Do not guess.
"""


def build_user_prompt(
    test_name: str,
    stress: StressResult,
    autopsy: GitAutopsyReport,
) -> str:
    """Assemble the user message that carries all evidence to the LLM."""
    parts: list[str] = []
    parts.append(f"# Flaky test under autopsy: `{test_name}`\n")
    parts.append("## Stress-loop result\n")
    parts.append(
        f"- Verdict: `{stress.verdict}` "
        f"({stress.failures}/{stress.total} runs failed)\n"
    )
    parts.append("### Representative failure log / stack trace\n")
    parts.append("```\n" + stress.representative_stack_trace + "\n```\n")

    parts.append("## Test file\n")
    parts.append(f"Path: `{autopsy.test_file_path or '<unknown>'}`\n")
    parts.append("```python\n" + autopsy.test_file_content + "\n```\n")

    for path, content in zip(autopsy.impl_file_paths, autopsy.impl_file_contents):
        parts.append(f"## Implementation file: `{path}`\n")
        parts.append("```python\n" + content + "\n```\n")

    if autopsy.recent_commits:
        parts.append("## Recent git history\n")
        for c in autopsy.recent_commits:
            parts.append(
                f"### {c['sha'][:8]} — {c['subject']} ({c['author']}, {c['date']})\n"
            )
            parts.append("```diff\n" + c["diff"] + "\n```\n")

    if autopsy.blame_snippet:
        parts.append("## Git blame (test file, first lines)\n")
        parts.append("```\n" + autopsy.blame_snippet + "\n```\n")

    parts.append("Now produce the JSON patch as instructed in the system prompt.")
    return "\n".join(parts)


class LLMClient(Protocol):
    """Minimal chat-completion interface used by :func:`generate_patch`."""

    def complete(self, system: str, user: str, cfg: AgentConfig) -> str: ...


class StubLLMClient:
    """Deterministic client used in tests and ``--dry-run`` mode.

    It produces a no-op patch so the rest of the pipeline (verify, PR) can be
    exercised end-to-end without an API key.
    """

    def complete(self, system: str, user: str, cfg: AgentConfig) -> str:
        return json.dumps(
            {
                "root_cause": "Stub: no real LLM was called.",
                "explanation": "Stub patch -- no changes.",
                "affected_files": [],
                "confidence": "low",
                "patch_diff": "",
            }
        )


class OpenAICompatibleClient:
    """Client that works against any OpenAI-compatible chat endpoint.

    This covers Anthropic's OpenAI-compat layer, OpenAI itself, vLLM, etc.
    We intentionally avoid SDK-specific typing so the same code path runs
    against all of them.
    """

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None) -> None:
        self.api_key = api_key
        self.base_url = base_url

    def complete(self, system: str, user: str, cfg: AgentConfig) -> str:
        import urllib.error
        import urllib.request

        key = self.api_key or cfg.llm_api_key
        if not key:
            raise RuntimeError("No LLM API key configured (set LLM_API_KEY or ANTHROPIC_API_KEY).")

        base = self.base_url or cfg.llm_base_url or "https://api.anthropic.com/v1"
        url = base.rstrip("/") + "/chat/completions"
        payload = {
            "model": cfg.llm_model,
            "max_tokens": cfg.llm_max_tokens,
            "temperature": cfg.llm_temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
                "anthropic-version": "2023-06-01",  # harmless for OpenAI; required for Anthropic
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM HTTP {exc.code}: {body[:500]}") from exc

        # OpenAI shape: choices[0].message.content
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"LLM response had no choices: {str(data)[:300]}")
        return choices[0]["message"]["content"]


_DIFF_FENCE_RE = re.compile(r"```(?:diff)?\s*(.*?)```", re.DOTALL)


def parse_llm_response(raw: str) -> PatchResult:
    """Parse the LLM's JSON response into a :class:`PatchResult`.

    Tolerates the model wrapping the JSON in a ```json fence or adding
    prose before/after it. The JSON object itself is located by the first
    ``{`` ... last ``}`` span, which is robust to both fenced and unfenced
    responses. Inner ```diff fences around the patch are stripped *after*
    JSON parsing so backticks inside the diff string never break extraction.
    """
    # Locate the JSON object directly in the raw response. This works whether
    # or not the model wrapped it in a ```json fence, because the fence sits
    # outside the braces. (Stripping the outer fence first used to corrupt
    # diffs that themselves contained triple backticks.)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        log.warning("LLM response did not contain JSON; treating as empty patch")
        return PatchResult("", raw, "unparseable", [], "low")

    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        log.warning("LLM JSON parse failed: %s", exc)
        return PatchResult("", raw, "unparseable", [], "low")

    # Preserve the diff verbatim except for leading whitespace the model may
    # have added. Do NOT strip trailing whitespace: `git apply` requires the
    # final hunk line to be newline-terminated.
    diff = (data.get("patch_diff") or "").lstrip()
    # Some models wrap the diff in fences inside the JSON string; strip them.
    inner = _DIFF_FENCE_RE.search(diff)
    if inner:
        diff = inner.group(1).lstrip()

    return PatchResult(
        patch_diff=diff,
        explanation=data.get("explanation", ""),
        root_cause=data.get("root_cause", ""),
        affected_files=list(data.get("affected_files") or []),
        confidence=data.get("confidence", "medium"),
    )


def generate_patch(
    test_name: str,
    stress: StressResult,
    autopsy: GitAutopsyReport,
    cfg: AgentConfig,
    client: Optional[LLMClient] = None,
) -> PatchResult:
    """High-level entry: build the prompt, call the LLM, parse the result."""
    client = client or (StubLLMClient() if cfg.dry_run else OpenAICompatibleClient())
    user = build_user_prompt(test_name, stress, autopsy)
    log.info("Calling LLM (%s) for test=%s prompt_chars=%d", cfg.llm_model, test_name, len(user))
    raw = client.complete(SYSTEM_PROMPT, user, cfg)
    result = parse_llm_response(raw)
    log.info(
        "LLM patch generated: confidence=%s files=%d diff_chars=%d",
        result.confidence, len(result.affected_files), len(result.patch_diff),
    )
    return result


def apply_patch(repo_dir, patch_diff: str) -> bool:
    """Apply a unified diff to ``repo_dir``. Returns True on success.

    Implemented by writing the diff to a temp file and shelling out to
    ``git apply`` so we get git's strict validation for free.
    """
    if not patch_diff.strip():
        return False
    import subprocess
    import tempfile

    # `git apply` rejects a patch whose final hunk line is not newline-
    # terminated ("corrupt patch at line N"). Models frequently omit the
    # trailing newline, so normalize it here.
    if not patch_diff.endswith("\n"):
        patch_diff = patch_diff + "\n"

    with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False) as fh:
        fh.write(patch_diff)
        path = fh.name
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "apply", "--whitespace=nowarn", path],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            log.warning("git apply failed: %s", proc.stderr.strip()[:500])
            return False
        return True
    finally:
        import os
        os.unlink(path)
