---
name: flaky-test-autopsy-agent
description: >
  Autonomous agent that catches intermittent (flaky) CI/CD test failures,
  reproduces them under stress with jitter injection, performs a root-cause
  autopsy using git history + an LLM, generates a verified patch, and opens a
  self-healing Pull Request. Use when the user mentions flaky tests, tests
  failing randomly in CI, GitHub Actions re-runs, race conditions in tests,
  "tests pass locally but fail in CI", flakiness detection, stress-testing
  tests, or wants an AI agent to auto-fix flaky tests. Also covers webhook
  receivers for workflow_run events, Docker sandboxes for isolated
  reproduction, pytest-repeat / jest stress loops, and automated PRs with an
  autopsy report. Trigger on "flaky test", "test flakiness", "CI keeps failing
  randomly", "race condition in my tests", "build a flaky test detector",
  "auto-fix flaky tests", "stress loop for tests" — even without the word
  "skill".
license: MIT
metadata:
  version: "0.2.0"
  author: "Flaky Autopsy Contributors"
---

# Flaky Test Autopsy Agent

An autonomous agent that turns "click Re-run on GitHub Actions" into a
self-healing Pull Request. When a CI workflow fails intermittently, the agent
catches the failure, reproduces it under stress, performs a root-cause
autopsy, writes a verified patch, and opens a PR with the diagnosis.

## When to use this skill

Use it when the user wants any of these:

- Detect or fix **flaky tests** (tests that pass sometimes and fail others).
- Build an agent/automation that reacts to **GitHub Actions failures**.
- **Stress-test** a test by running it N times to surface a race condition.
- Diagnose **race conditions**, missing `await`, shared global state, or
  unmocked network timeouts in tests.
- Automatically open **self-healing PRs** for CI failures.

Do **not** use it for: a one-off "run my tests" request (just run them), or
for genuine hard failures that are 100% reproducible (those need a normal
debugging session, not a flaky-test autopsy — the agent classifies them
`consistently_failing` and refuses to guess a fix).

## Architecture at a glance

```
workflow_run failed  -->  webhook  -->  clone @ commit
                                              |
                                              v
                              stress-loop (50x + jitter)
                                              |
                            classify: flaky?  consistent? stable?
                                              |
                              flaky  -->  git autopsy (blame, recent diff)
                                              |
                              LLM patch  -->  apply + re-verify (50x)
                                              |
                              open self-healing PR with autopsy report
```

## Repository layout

```
flaky-test-autopsy-agent/                 # repo = a Claude Code plugin
├── .claude-plugin/
│   ├── plugin.json                        # plugin manifest
│   ├── marketplace.json                   # marketplace catalog
│   └── icon.png
├── skills/
│   └── flaky-test-autopsy-agent/          # the skill bundle (name matches dir)
│       ├── SKILL.md                       # THIS file — Anthropic Agent Skill
│       ├── references/                    # deep-dive docs, loaded on demand
│       │   ├── architecture.md
│       │   ├── claude-integration.md      # how to load this skill in every Claude surface
│       │   ├── prompt-engineering.md
│       │   └── troubleshooting.md
│       └── LICENSE
├── commands/                              # plugin slash commands → /flaky-test-autopsy:*
│   ├── flaky-autopsy.md                      # /flaky-test-autopsy:flaky-autopsy
│   ├── flaky-autopsy-stress.md
│   ├── flaky-autopsy-propose.md
│   └── flaky-autopsy-dry-run.md
├── agents/
│   └── flaky-autopsy.md                   # delegated subagent definition
├── .claude/                               # synced mirror of commands/ + agents/
│   ├── commands/                             (for direct-repo dev use)
│   └── agents/
├── .mcp.json                              # project-scoped MCP server config
├── agent/                                 # the Python package (runtime)
│   ├── config.py  models.py  webhook.py  sandbox.py  stress_loop.py
│   ├── git_autopsy.py  llm_patch.py  github_pr.py  orchestrator.py  cli.py
│   └── mcp_server.py                      # MCP server (FastMCP)
├── scripts/
│   ├── stress_loop.sh                     # bash stress loop run inside the sandbox
│   ├── sync_commands.sh                   # sync commands/ -> .claude/commands/
│   └── validate_skill_bundle.py           # skill-bundle conformance checker
├── .github/workflows/autopsy.yml          # the GitHub Action that triggers the agent
├── README.md  pyproject.toml  requirements.txt  Dockerfile  LICENSE
├── SECURITY.md  SUPPORT.md  USER-GUIDE.md  CONTRIBUTING.md  CHANGELOG.md  CODE_OF_CONDUCT.md  AGENTS.md
├── tests/                                 # unit tests (pytest)
└── examples/                              # sample .env + sample webhook payload
```

## Using this skill in Claude

This skill ships as a **Claude Code plugin** and also works as a plain Agent
Skill. Pick the surface that fits the task; see `references/claude-integration.md`
for full setup details.

- **As a Claude Code plugin (recommended):** install once and the skill, slash
  commands, and subagent all light up:
  ```
  claude plugin marketplace add for-tristan/flaky-test-autopsy-agent
  claude plugin install flaky-test-autopsy-agent@flaky-autopsy
  ```
  Then `pip install -e ".[mcp]"` so the slash commands can invoke the runtime.

- **Claude.ai & Claude Desktop (Agent Skill):** upload the
  `skills/flaky-test-autopsy-agent/` bundle via Settings → Customize. Claude
  reads this `SKILL.md` and follows the procedure below. No code runs on the
  host — Claude reasons and asks you to run commands.

- **Claude Code (slash commands + subagent):** the files in `commands/` become
  `/flaky-test-autopsy:flaky-autopsy`, `…:flaky-autopsy-stress`,
  `…:flaky-autopsy-propose`, `…:flaky-autopsy-dry-run` (plugin-scoped) — or
  plain `/flaky-autopsy` etc. when the repo is opened directly. `agents/flaky-autopsy.md`
  defines a delegated subagent that owns the whole autopsy lifecycle.

- **Claude Desktop & Claude Code (MCP):** `agent/mcp_server.py` exposes the
  pipeline as structured tools (`flaky_run_autopsy`, `flaky_stress_test`,
  `flaky_git_autopsy`, `flaky_propose_patch`, `flaky_show_config`). Register it
  via `.mcp.json` (Claude Code, opened from this repo) or the Desktop config.

## How to drive an autopsy (read this section in full before starting)

If you are Claude using this skill, follow this exact order:

1. **Read the user's situation.** Are they (a) integrating the agent into a
   repo, (b) debugging one specific flaky test right now, or (c) extending the
   agent itself? The next step differs for each.

2. **For integration:** walk them through the GitHub-Action setup below.
   Emphasize that `LLM_API_KEY` must be a repository secret, never in code.
   `GITHUB_TOKEN` is provided automatically by GitHub Actions.

3. **For debugging a specific flaky test:** run the CLI locally against their
   checkout. Start small to get a fast signal, then escalate:
   ```
   flaky-autopsy run --repo ./my-repo \
     --test "pytest tests/test_foo.py::test_bar" \
     --stress-runs 10 --no-docker
   ```
   If the test is confirmed flaky at 10 runs, escalate to `--stress-runs 50`
   for a confident verdict, then let the agent generate and verify a patch.

4. **Always classify before fixing.** The stress loop returns a `verdict`:
   `stable` (0 failures), `consistently_failing` (all failures), or `flaky`
   (some of each). Only `flaky` triggers an autopsy. If the verdict is
   `consistently_failing`, tell the user this is a real bug, not flakiness,
   and stop — do not ask the LLM to guess a fix.

5. **Gather evidence, then patch.** `git_autopsy.perform_autopsy` reads the
   test file, infers the implementation files it imports, pulls recent
   commits + diffs, and runs `git blame`. That bundle is the LLM prompt.
   Read `references/prompt-engineering.md` before tuning the prompt for a new
   language/runtime.

6. **Verify before opening a PR.** The patch is applied and the stress loop is
   re-run (`verify_runs`). A PR is opened only if `failures_after == 0` and
   `cfg.open_pr` is true. Never open a PR for an unverified patch.

7. **For extending the agent:** the clean seams are the `Sandbox`,
   `StressLoop`, and `LLMClient` protocols. Read
   `references/architecture.md` before changing `orchestrator.py` — the
   stage contract (plain dataclasses in, plain dataclasses out) is what keeps
   the pipeline testable.

8. **Always read the relevant reference file before touching that area:**
   - `references/architecture.md` — stage contracts, data flow, backends.
   - `references/claude-integration.md` — loading this skill in Claude.
   - `references/prompt-engineering.md` — how the LLM patch prompt is built.
   - `references/troubleshooting.md` — false-positive / cost / env-error
     pitfalls from the design doc, with concrete mitigations.

## Quickstart

### Option A — as a GitHub Action (recommended)

1. Copy this repo into your project (or add it as a submodule).
2. Add the workflow at `.github/workflows/autopsy.yml` to your repo.
3. Set repository secrets:
   - `LLM_API_KEY` (Anthropic or OpenAI-compatible key)
   - `GITHUB_TOKEN` is provided automatically by GitHub Actions.
4. On the next `workflow_run` failure for your `CI` workflow, the autopsy
   runs automatically and (if a fix is found and verified) opens a PR.

### Option B — standalone CLI

```bash
pip install -e .
flaky-autopsy run \
  --repo https://github.com/owner/name.git \
  --commit abc123 \
  --test "pytest tests/test_foo.py::test_bar" \
  --stress-runs 50 --verify-runs 50 --no-docker
```

### Option C — webhook receiver (self-hosted)

```bash
flaky-autopsy serve --host 0.0.0.0 --port 8080
# Point your GitHub webhook (workflow_run event) at http://your-host/github-webhook
```

### Option D — inside Claude (MCP / slash commands)

See `references/claude-integration.md`. Short version:

```bash
pip install -e ".[mcp]"
# Claude Code: the .mcp.json in this repo registers the server automatically.
# Claude Desktop: add the server block to your claude_desktop_config.json.
```

Then ask Claude: *"run a flaky-test autopsy on ./my-repo for
`pytest tests/test_foo.py::test_bar`"* and it will call the MCP tools.

## Configuration reference

All config is environment-driven (see `agent/config.py`). The important ones:

| Env var | Default | Purpose |
| --- | --- | --- |
| `FLAKY_STRESS_RUNS` | `50` | runs in the reproduction stress loop |
| `FLAKY_VERIFY_RUNS` | `50` | runs in the post-patch verification loop |
| `FLAKY_JITTER_MAX_SEC` | `2` | max random sleep injected between runs |
| `FLAKY_PER_RUN_TIMEOUT_SEC` | `300` | per-run hard timeout |
| `FLAKY_USE_DOCKER` | `1` | `0` runs tests on the host (CI mode) |
| `FLAKY_CPU_THROTTLE_PERCENT` | `0` | Docker CPU quota (0 = unlimited) |
| `FLAKY_MEMORY_LIMIT` | `2g` | Docker container memory cap |
| `FLAKY_LLM_MODEL` | `claude-3-5-sonnet-20241022` | model id |
| `LLM_API_KEY` / `ANTHROPIC_API_KEY` | — | LLM credentials (env only) |
| `GITHUB_TOKEN` / `GH_TOKEN` | — | GitHub token (env only) |
| `FLAKY_DRY_RUN` | `0` | stub LLM, no push, no PR |
| `FLAKY_OPEN_PR` | `1` | set `0` to stop before opening a PR |

See `examples/.env.example` for a ready-to-copy template.

## Security notes (read before deploying)

- The agent clones arbitrary repos and runs their tests inside a sandbox. In
  production **always** use the Docker backend (`FLAKY_USE_DOCKER=1`) so a
  malicious test cannot reach the host. The GitHub-Action mode is safe
  without Docker because the runner itself is ephemeral.
- Treat the user's GitHub token and LLM key as secrets. This repo never
  writes them to disk and never logs them. If a token was shared in chat,
  revoke it immediately and rotate — never paste a live token into a prompt.
- The webhook receiver supports HMAC signature verification. Set
  `FLAKY_WEBHOOK_SECRET` and enable it.

## What this skill is NOT

- Not a general CI/CD tool. It only handles **intermittent** failures; a
  hard, always-fails test will be classified `consistently_failing` and
  skipped (the agent refuses to "fix" real bugs by guessing).
- Not a substitute for human review of the PR. The patch is verified by
  re-running the stress loop, but reviewers should still sanity-check it.

## License

MIT — see `LICENSE`.
