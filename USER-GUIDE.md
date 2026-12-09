# User Guide

A walkthrough from a clean install to a self-healing Pull Request, plus how to
read the output and tune the agent. If you only want the 60-second version,
read [README.md](README.md); this guide is for a first real run.

## 1. Install

The fastest path is the Claude Code plugin (one install gives you the skill,
slash commands, and subagent):

```bash
claude plugin marketplace add for-tristan/flaky-test-autopsy-agent
claude plugin install flaky-test-autopsy-agent@flaky-autopsy
pip install -e ".[mcp]"          # so the commands/MCP server can run the runtime
```

Prefer plain CLI or direct-repo use? See
[claude-integration.md](skills/flaky-test-autopsy-agent/references/claude-integration.md)
for every surface. The rest of this guide uses the CLI form; the slash commands
and MCP tools do the same things.

Set the two secrets the runtime needs (environment only — never commit them):

```bash
export LLM_API_KEY=sk-...        # Anthropic or OpenAI-compatible
export GITHUB_TOKEN=ghp_...      # only needed to open PRs
```

## 2. Your first autopsy

You have a repo where `tests/test_cache.py::test_concurrent_get` passes locally
but fails ~1 run in 5 on CI. Work in this order:

### Step A — dry run (no credentials, no LLM, no push)

```bash
FLAKY_DRY_RUN=1 flaky-autopsy run \
  --repo ./my-repo \
  --test "pytest tests/test_cache.py::test_concurrent_get" \
  --no-docker
```

This proves the sandbox clones, the stress loop runs, and the git autopsy
collects evidence — with a stubbed LLM and no PR. If this fails, fix the wiring
before burning real model calls. Common failures are in
[troubleshooting.md](skills/flaky-test-autopsy-agent/references/troubleshooting.md).

### Step B — stress-only (no LLM, no PR, real reproduction)

```bash
flaky-autopsy run --repo ./my-repo \
  --test "pytest tests/test_cache.py::test_concurrent_get" \
  --stress-runs 50 --no-docker --no-llm
```

You get a classification:

- `0/50` failures → **stable**. The test is not flaky; CI saw a one-off.
  Nothing more to do.
- `50/50` failures → **consistently_failing**. This is a real bug, not
  flakiness. The agent stops and tells you to fix it as a human. (This guard
  exists on purpose: it stops the agent "fixing" a test that is simply broken.)
- `1..49/50` failures → **flaky**. Continue to step C.

### Step C — full autopsy (LLM patch + verify + PR)

```bash
flaky-autopsy run --repo ./my-repo \
  --test "pytest tests/test_cache.py::test_concurrent_get" \
  --stress-runs 50 --verify-runs 50
```

Leave `FLAKY_USE_DOCKER=1` (the default) for any repo you did not write. The
agent: gathers blame + recent-diff evidence → asks the LLM for a unified diff
→ applies it with strict `git apply` → re-runs the stress loop 50× → and only
if the flakiness is eliminated, opens a Pull Request with the autopsy report.

## 3. Reading the autopsy report

Every PR the agent opens (and every `flaky_propose_patch` / `flaky_run_autopsy`
result) carries the same structure:

| Section | What it tells you |
| --- | --- |
| **VERDICT** | `flaky` / `consistently_failing` / `stable` + the failure ratio (e.g. `9/50`). |
| **REPRODUCTION** | The exact command + jitter used, and the failure count across the stress loop. |
| **VERIFICATION** | Post-patch stress-loop result. For a merged PR this is `0/50`. |
| **ROOT CAUSE** | The human-readable cause: the blamed line, the recent diff that introduced the race, the import graph that shows the shared mutable state. |
| **PATCH** | The unified diff that was applied and verified. |
| **PR** | The branch name and PR URL (if opened). |

If `VERDICT` is `consistently_failing`, there is no `PATCH`/`PR` section — the
agent declined. That is the correct behavior; read `ROOT CAUSE` and fix the bug
yourself.

## 4. Tuning

All knobs are environment variables (see `examples/.env.example` for the full
list):

| Variable | Default | When to change it |
| --- | --- | --- |
| `FLAKY_STRESS_RUNS` | `50` | Lower to `20` for a fast smoke; raise to `100+` for a rare (~1%) flake. |
| `FLAKY_VERIFY_RUNS` | `50` | Match `STRESS_RUNS` so verification is statistically comparable. |
| `FLAKY_JITTER_MAX_SEC` | `2` | Raise if the race needs more timing spread to reproduce; lower for speed. |
| `FLAKY_USE_DOCKER` | `1` | `0` only on an ephemeral CI runner. |
| `FLAKY_LLM_MODEL` | `claude-3-5-sonnet-20241022` | Any OpenAI-compatible model id your endpoint serves. |
| `FLAKY_DRY_RUN` | `0` | `1` stubs the LLM and skips push/PR — for wiring checks. |
| `FLAKY_DEBUG` | `0` | `1` writes a per-run transcript under `./flaky-debug/`. |

Cost note: the 50× stress loop only runs on tests that already failed once in
CI, and the LLM is called once per flaky test (plus the autopsy context). A
typical flaky-test fix is a single-digit-cent LLM call.

## 5. Running it as a GitHub Action (production)

Drop `.github/workflows/autopsy.yml` into the repo whose CI you want to
self-heal, point its `workflow_run` trigger at your `CI` workflow, and add
`LLM_API_KEY` as a repository secret. On the next intermittent CI failure the
autopsy runs on GitHub's runner and opens a PR against the repo. `GITHUB_TOKEN`
is provided automatically by Actions — do not paste one.

For the webhook (self-hosted) path instead of the Action, run
`flaky-autopsy serve --host 0.0.0.0 --port 8080` behind TLS, set
`FLAKY_WEBHOOK_SECRET`, and configure the GitHub webhook (Content-Type
`application/json`, Event `workflow_run`) to point at
`https://your-host/github-webhook`.

## 6. Security checklist before production

Read [SECURITY.md](SECURITY.md) in full. The non-negotiables:

- `FLAKY_USE_DOCKER=1` for any repo you did not write.
- `FLAKY_WEBHOOK_SECRET` set and matched on the GitHub side (if using the
  webhook receiver).
- `LLM_API_KEY` / `GITHUB_TOKEN` as Actions secrets or env-manager values —
  never in the repo.
- `GITHUB_TOKEN` scoped to `contents: write` only.

## 7. Which surface for which job

- **Explain or plan a flaky-test investigation** → the Agent Skill (Claude
  reasons from `SKILL.md`; no code runs on the host).
- **Quick one-shot from the Claude Code prompt** → `/flaky-autopsy-stress`
  first (cheap), then `/flaky-autopsy`.
- **Let Claude own the whole investigation** → delegate to the `flaky-autopsy`
  subagent.
- **Structured tool calls from Claude Desktop or another MCP client** → the
  MCP server (`flaky_run_autopsy`, `flaky_stress_test`, `flaky_git_autopsy`,
  `flaky_propose_patch`, `flaky_show_config`).
- **Fully automated, no Claude in the loop** → the GitHub Action or webhook
  receiver.

## 8. When something goes wrong

Start with
[troubleshooting.md](skills/flaky-test-autopsy-agent/references/troubleshooting.md).
If it is not covered there, follow [SUPPORT.md](SUPPORT.md) and file an issue
with the debug log and the classification result.
