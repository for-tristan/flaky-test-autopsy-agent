# Architecture

This document is the source of truth for how data flows through the agent and
where the extension seams are. Read it before changing the orchestrator.

## Stage contract

Every stage is a pure function that takes dataclasses in and returns
dataclasses out. Side effects (git, docker, HTTP, LLM) live behind one of
three protocols so the whole pipeline can be exercised with fakes:

```
            FailureContext (webhook payload)
                       |
                       v
        +----------- clone -----------+
        |                             |
   DockerSandbox                  LocalSandbox     <-- Sandbox protocol
        |                             |
        +-------- repo_dir -----------+
                       |
                       v
   StressLoop.run(repo_dir, test_command, N)  --> StressResult
                       |
        classify: cfg.is_flaky(failures)?
                       |
            flaky        consistently_failing / stable
              |                              (skip, return report)
              v
   git_autopsy.perform_autopsy(repo_dir, test) --> GitAutopsyReport
                       |
                       v
   llm_patch.generate_patch(...) --> PatchResult
                       |
                       v
   llm_patch.apply_patch(repo_dir, diff) --> bool
                       |
                       v
   StressLoop.run(... verify_runs ...) --> StressResult (verify)
                       |
                       v
   github_pr.open_self_healing_pr(...) --> PR html_url
                       |
                       v
              AutopsyReport (rendered to PR body)
```

## Protocols (the extension seams)

### `Sandbox` (`agent/sandbox.py`)

```python
class Sandbox(Protocol):
    def clone_repo(self, repo_url: str, commit_sha: str) -> Path: ...
    def run(self, command: str, *, cwd: Path, timeout_sec: int) -> CommandResult: ...
    def cleanup(self) -> None: ...
```

Two implementations ship:
- `LocalSandbox` -- runs commands on the host in a temp dir. Used in CI mode
  (`FLAKY_USE_DOCKER=0`) and in tests.
- `DockerSandbox` -- spins an ephemeral container per run. Used in self-hosted
  mode for isolation.

To add a new backend (Modal, Fly.io, Daytona, k8s pod), implement the three
methods and have `make_sandbox()` return it.

### `StressLoop` (`agent/stress_loop.py`)

```python
class StressLoop:
    def run(self, sandbox, repo_dir, test_command, runs, cfg) -> StressResult: ...
```

Two implementations ship:
- `ShellStressLoop` -- delegates to `scripts/stress_loop.sh`. Production path.
- `PythonStressLoop` -- pure Python. Test path and fallback.

### `LLMClient` (`agent/llm_patch.py`)

```python
class LLMClient(Protocol):
    def complete(self, system: str, user: str, cfg: AgentConfig) -> str: ...
```

Implementations:
- `OpenAICompatibleClient` -- stdlib-only, works against Anthropic / OpenAI /
  vLLM / LiteLLM.
- `StubLLMClient` -- deterministic, used in `--dry-run` and tests.

## Data model

All dataclasses live in `agent/models.py`. The key invariant: **a stage never
mutates its input**, it returns a new object. This is what makes the
orchestrator composable and testable.

| Stage | Input | Output |
| --- | --- | --- |
| webhook | raw GitHub JSON | `WebhookPayload` |
| failure context | `WebhookPayload` | `FailureContext` |
| stress loop | repo_dir + test_command + cfg | `StressResult` |
| git autopsy | repo_dir + `FailedTest` | `GitAutopsyReport` |
| llm patch | `StressResult` + `GitAutopsyReport` + cfg | `PatchResult` |
| verify | repo_dir + test_command + cfg | `StressResult` |
| PR | `AutopsyReport` + cfg | PR JSON dict |

## Backend selection at runtime

`make_sandbox(cfg)` returns a `DockerSandbox` when `cfg.use_docker` is true
AND the Docker daemon is reachable. If the daemon is missing it falls back to
`LocalSandbox` with a warning -- this keeps local development frictionless.

`make_stress_loop(cfg)` returns the `ShellStressLoop` when its script exists,
else the `PythonStressLoop`. This means tests that don't ship the script still
work.

## Why classify before the autopsy

The agent refuses to "fix" a hard bug by guessing. The classifier
(`cfg.is_flaky(failures)`) is the gate:

- `0/N` failures: the test is stable. Either the original failure was a
  one-off env hiccup, or it has already been fixed on `main`. Skip.
- `N/N` failures: the test is consistently broken. A patch needs a human who
  understands the feature, not an LLM pattern-matching on a stack trace. Skip
  and surface the failure for normal triage.
- `1..N-1` failures: flaky. Continue to the autopsy.

This is also the primary cost control: the expensive LLM call only happens
for tests that are genuinely intermittent.

## Concurrency model

The webhook receiver dispatches via `BackgroundTasks` so the HTTP response
returns within GitHub's 10s timeout. The orchestrator itself is `async` only
because FastAPI expects it; the heavy work (stress loop, git, LLM) is
synchronous and run on the event loop's thread. For high-throughput
self-hosting, wrap the synchronous stages in `asyncio.to_thread(...)`.
