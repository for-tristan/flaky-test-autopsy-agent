# Flaky Test Autopsy Agent 🩺

> Catch intermittent CI failures, reproduce them under stress, diagnose the
> root cause with an LLM, and open a **self-healing Pull Request** -- all
> automatically.

If your team has ever said "just re-run it, it'll pass" on GitHub Actions,
this agent is for you.

## What it does

When a CI workflow fails **intermittently** (passes sometimes, fails others),
the agent:

1. **Catches** the failure via a GitHub `workflow_run` webhook (or manual trigger).
2. **Isolates & reproduces** it in an ephemeral Docker sandbox at the exact
   failing commit.
3. **Stress-tests** the failing test 50 times with injected CPU/network jitter
   to force the race condition to manifest.
4. **Classifies** the result:
   - `0/50` failures → stable, no problem
   - `50/50` failures → consistently failing → real bug or env error, skipped
   - `1..49/50` failures → **flaky** → continue
5. **Performs a git autopsy** -- reads the test, the code it calls, recent
   commits, and `git blame`.
6. **Generates a patch** with an LLM (Claude 3.5 Sonnet / GPT-4o / any
   OpenAI-compatible endpoint).
7. **Verifies** the patch by re-running the stress loop 50 more times.
8. **Opens a Pull Request** with a full autopsy report (root cause, fix,
   before/after flakiness ratio).

## Quickstart

### As a GitHub Action (recommended)

1. Add `.github/workflows/autopsy.yml` from this repo to your project.
2. Add a repository secret `LLM_API_KEY` (Anthropic or OpenAI-compatible).
3. On the next `workflow_run` failure of your `CI` workflow, the autopsy
   runs automatically and opens a PR if a verified fix is found.

```yaml
# .github/workflows/autopsy.yml (excerpt)
on:
  workflow_run:
    workflows: ["CI"]
    types: [completed]
```

### Standalone CLI

```bash
pip install -e .
flaky-autopsy run \
  --repo https://github.com/owner/name.git \
  --commit abc123 \
  --test "pytest tests/test_foo.py::test_bar" \
  --stress-runs 50 --verify-runs 50 --no-docker
```

### Self-hosted webhook receiver

```bash
flaky-autopsy serve --host 0.0.0.0 --port 8080
```

Point your GitHub webhook (Content-Type: `application/json`, Event:
`workflow_run`) at `https://your-host/github-webhook`.

### Inside Claude (plugin, skill, slash commands, MCP server)

This repo is a **Claude Code plugin** that also works as a plain Agent Skill.
Install it once and the skill, slash commands, and subagent all light up:

```bash
# From a published GitHub repo (replace for-tristan with your fork's owner):
claude plugin marketplace add for-tristan/flaky-test-autopsy-agent
claude plugin install flaky-test-autopsy-agent@flaky-autopsy
# Or from a local clone / the unzipped release:
claude plugin marketplace add /path/to/flaky-test-autopsy-agent
claude plugin install flaky-test-autopsy-agent@flaky-autopsy

pip install -e ".[mcp]"          # so commands/MCP server can run the runtime
export LLM_API_KEY=sk-...        # env only, never in config
export GITHUB_TOKEN=ghp-...      # only needed to open PRs
```

After install: the skill auto-loads on flaky-test mentions; slash commands are
plugin-scoped (`/flaky-test-autopsy:flaky-autopsy`, `…:flaky-autopsy-stress`,
`…:flaky-autopsy-propose`, `…:flaky-autopsy-dry-run`); the subagent is
delegatable. Or just ask: *"run a flaky-test autopsy on ./my-repo for
`pytest tests/test_foo.py::test_bar`"* and Claude will drive the MCP tools.

Prefer opening the repo directly? The `.claude/commands/` mirror gives you
unscoped `/flaky-autopsy`, and `.mcp.json` auto-registers the MCP server. Full
per-surface setup (including Claude Desktop and Claude.ai) is in
[`skills/flaky-test-autopsy-agent/references/claude-integration.md`](skills/flaky-test-autopsy-agent/references/claude-integration.md).

## Repository layout

```
.claude-plugin/         plugin.json + marketplace.json + icon.png (the plugin manifest)
skills/
  flaky-test-autopsy-agent/   the skill bundle (SKILL.md + references/ + LICENSE)
commands/               plugin slash commands (/flaky-test-autopsy:flaky-autopsy, ...)
agents/                 plugin subagent (flaky-autopsy.md)
.claude/                synced mirror of commands/ + agents/ (for direct-repo dev)
.mcp.json               project-scoped MCP server config (Claude Code)
agent/                  the Python package (runtime)
  config.py  models.py  webhook.py  sandbox.py  stress_loop.py
  git_autopsy.py  llm_patch.py  github_pr.py  orchestrator.py  cli.py
  mcp_server.py         MCP server (Claude Desktop / Claude Code tools)
scripts/
  stress_loop.sh        the bash stress loop
  sync_commands.sh      sync commands/ -> .claude/commands/
  validate_skill_bundle.py   skill-bundle conformance checker
.github/workflows/autopsy.yml   the trigger
.github/ISSUE_TEMPLATE/         bug report + feature request templates
.github/pull_request_template.md
SECURITY.md  SUPPORT.md  USER-GUIDE.md  CONTRIBUTING.md  CHANGELOG.md  CODE_OF_CONDUCT.md  AGENTS.md
tests/                  unit tests (pytest)
examples/               sample .env + sample webhook payload
```

## Configuration

Everything is environment-driven. See `examples/.env.example` for the full
list. The most important:

| Variable | Default | Purpose |
| --- | --- | --- |
| `FLAKY_STRESS_RUNS` | `50` | reproduction loop count |
| `FLAKY_VERIFY_RUNS` | `50` | post-patch verification count |
| `FLAKY_JITTER_MAX_SEC` | `2` | max random sleep between runs |
| `FLAKY_USE_DOCKER` | `1` | `0` = run on host (CI mode) |
| `FLAKY_LLM_MODEL` | `claude-3-5-sonnet-20241022` | model id |
| `LLM_API_KEY` | — | LLM credentials (env only) |
| `GITHUB_TOKEN` | — | GitHub token (env only) |
| `FLAKY_DRY_RUN` | `0` | stub LLM, no push, no PR |

## Key engineering challenges (and how this agent handles them)

- **False positives** (env errors vs real flakiness): the classifier requires
  `0 < failures < total` before opening an autopsy. A test that fails 50/50 is
  treated as a real bug and left alone.
- **Cost management**: the agent only runs the 50x stress loop on tests that
  already failed once in CI. Tunable via `FLAKY_STRESS_RUNS`.
- **Sandbox security**: the Docker backend isolates untrusted test code from
  the host. In CI mode the runner itself is ephemeral so Docker is optional.
- **Patch safety**: patches are applied with `git apply` (strict validation),
  then re-verified by another 50 runs before a PR is opened. The agent never
  opens a PR for a patch that doesn't eliminate the flakiness.

## Development

```bash
pip install -e ".[dev]"
pytest -q
python scripts/validate_skill_bundle.py   # skill-bundle conformance check
```

## Health & support

- [USER-GUIDE.md](USER-GUIDE.md) — end-to-end walkthrough from install to a self-healing PR.
- [SECURITY.md](SECURITY.md) — the security model (sandbox, secrets, webhook signatures) and how to report a vulnerability.
- [SUPPORT.md](SUPPORT.md) — getting help and the bug-report checklist.
- [CONTRIBUTING.md](CONTRIBUTING.md) — dev setup and the rules the validator enforces.
- [CHANGELOG.md](CHANGELOG.md) — release history.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — contributor standards.
- [AGENTS.md](AGENTS.md) — guidelines for AI agents contributing to this repo.

## License

MIT. See [LICENSE](LICENSE).
