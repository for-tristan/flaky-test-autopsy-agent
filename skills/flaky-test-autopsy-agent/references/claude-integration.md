# Claude integration

This agent ships as **one bundle that works across every Claude surface**.
The same Python package powers all of them; pick the surface that fits the
task.

| Surface | What it is | Files |
| --- | --- | --- |
| **Claude Code plugin** | One install gives you the skill + slash commands + subagent. | `.claude-plugin/plugin.json`, `marketplace.json` |
| **Anthropic Agent Skill** | Claude reads `SKILL.md` and reasons through the autopsy step by step. Works in Claude.ai, Claude Desktop, and Claude Code's skill system. | `skills/flaky-test-autopsy-agent/SKILL.md` |
| **Claude Code slash commands** | `/flaky-test-autopsy:flaky-autopsy` and friends map directly to CLI entry points. | `commands/*.md` (mirrored to `.claude/commands/`) |
| **Claude Code subagent** | A delegated agent that owns the whole autopsy lifecycle. | `agents/flaky-autopsy.md` |
| **MCP server** | The pipeline exposed as structured tools Claude can call. Works in Claude Desktop and Claude Code. | `agent/mcp_server.py`, `.mcp.json` |

All four are additive — install the plugin for the lot, or use any surface on
its own.

## Prerequisites

```bash
cd flaky-test-autopsy-agent
pip install -e ".[mcp]"      # core deps + the MCP SDK
```

Secrets come from the environment (or a `.env` in the project root), never
from config files that Claude reads:

```bash
export LLM_API_KEY=sk-...          # Anthropic or OpenAI-compatible
export GITHUB_TOKEN=ghp_...        # only needed to open PRs
# Optional tuning:
export FLAKY_STRESS_RUNS=50
export FLAKY_USE_DOCKER=0          # 1 to isolate untrusted repos
```

See `examples/.env.example` for every variable.

---

## 0. Install as a Claude Code plugin (recommended)

One install lights up the skill, the slash commands, and the subagent together:

```bash
# From a published GitHub repo (replace for-tristan with your fork's owner):
claude plugin marketplace add for-tristan/flaky-test-autopsy-agent
claude plugin install flaky-test-autopsy-agent@flaky-autopsy

# Or from a local clone / the unzipped release:
claude plugin marketplace add /absolute/path/to/flaky-test-autopsy-agent
claude plugin install flaky-test-autopsy-agent@flaky-autopsy
```

`flaky-autopsy` is the marketplace name (`.claude-plugin/marketplace.json` →
`name`); `flaky-test-autopsy-agent` is the plugin name. After install:

- The skill auto-loads when a message matches its `description`.
- Slash commands are plugin-scoped: `/flaky-test-autopsy:flaky-autopsy`,
  `…:flaky-autopsy-stress`, `…:flaky-autopsy-propose`, `…:flaky-autopsy-dry-run`.
- The subagent is available for delegation.

The slash commands and MCP server invoke the Python runtime, so also run
`pip install -e ".[mcp]"` from the plugin source so `python -m agent.cli` and
`python -m agent.mcp_server` resolve. Validate the bundle anytime with
`python scripts/validate_skill_bundle.py` (checks `name` = dir name,
`description` ≤ 1024 chars, no `.claude-plugin/` inside the skill bundle, and
that every cited `references/` file exists).

---

## 1. Anthropic Agent Skill (Claude.ai, Claude Desktop, Claude Code)

`SKILL.md` is a standard Anthropic Agent Skill: YAML frontmatter
(`name` + `description`) followed by model-facing instructions. Claude loads
it and follows the procedure in "How to drive an autopsy" when a message
matches the description (flaky tests, intermittent CI failures, race
conditions, etc.).

### Claude Code

The skill bundle lives at `skills/flaky-test-autopsy-agent/` (SKILL.md + the
`references/` it cites + LICENSE). The easiest way to load it is to install
the whole repo as a plugin (see §0 above) — the skill then auto-discovers. If
you prefer skill-only, copy the bundle into your project's skills directory:

```
.claude/skills/flaky-test-autopsy-agent/SKILL.md
```

The `references/` folder must travel with `SKILL.md` because the skill
instructs Claude to read those files on demand (progressive disclosure).

### Claude Desktop / Claude.ai

Follow Anthropic's official skill-loading guide for your surface. The skill
body is self-contained instructions; the `references/` files are read by
Claude when it needs the deeper detail. No code runs on the host in
skill-only mode — Claude reasons and asks you to run commands.

---

## 2. Claude Code slash commands

The canonical command files live in `commands/` (plugin-scoped when installed
as a plugin). `scripts/sync_commands.sh` mirrors them into `.claude/commands/`
so they also work as unscoped `/flaky-autopsy` when you open this repo directly
in Claude Code.

| Command (plugin-scoped) | (direct-repo) | What it does |
| --- | --- | --- |
| `/flaky-test-autopsy:flaky-autopsy` | `/flaky-autopsy` | Full pipeline: stress → autopsy → LLM patch → verify → PR. |
| `…:flaky-autopsy-stress` | `/flaky-autopsy-stress` | Just reproduce + classify (cheap, no LLM, no PR). |
| `…:flaky-autopsy-propose` | `/flaky-autopsy-propose` | Draft an LLM patch and write it to disk; no apply, no PR. |
| `…:flaky-autopsy-dry-run` | `/flaky-autopsy-dry-run` | Validate the sandbox + stress loop with a stubbed LLM. |

Usage (direct-repo form; prefix with `flaky-test-autopsy:` when plugin-scoped):

```
/flaky-autopsy ./my-repo "pytest tests/test_foo.py::test_bar" --stress-runs 50 --no-docker
/flaky-autopsy-stress ./my-repo "npm test -- -t 'adds numbers'" --runs 10
/flaky-autopsy-dry-run ./my-repo "pytest tests/test_foo.py::test_bar"
```

Each command file is plain Markdown with YAML frontmatter (`description`,
`argument-hint`, `allowed-tools`); edit `commands/*.md` and re-run
`bash scripts/sync_commands.sh` to propagate to `.claude/commands/`.

### Claude Code subagent

`agents/flaky-autopsy.md` defines a delegated subagent that owns the full
autopsy lifecycle. Claude Code can hand off an entire investigation to it
("delegate the flaky-test investigation to the flaky-autopsy subagent") and
get back a structured `VERDICT / REPRODUCTION / VERIFICATION / ROOT CAUSE /
PATCH / PR` summary. The subagent runs in its own context window with a
bounded tool set (`Bash`, `Read`, `Write`, `Grep`, `Glob`).

---

## 3. MCP server (Claude Desktop + Claude Code)

The MCP server exposes five tools:

| Tool | Purpose |
| --- | --- |
| `flaky_show_config` | Return resolved config (secrets shown only as `has_*` booleans). |
| `flaky_stress_test` | Reproduce + classify a test (no LLM, no PR). |
| `flaky_git_autopsy` | Gather blame / commits / impl-file evidence. |
| `flaky_propose_patch` | Stress + autopsy + LLM patch; returns the diff, applies nothing. |
| `flaky_run_autopsy` | Full end-to-end pipeline (async). |

### Claude Code

The repo includes a project-scoped `.mcp.json`:

```json
{
  "mcpServers": {
    "flaky-autopsy": {
      "command": "python",
      "args": ["-m", "agent.mcp_server"],
      "env": {}
    }
  }
}
```

Claude Code auto-loads `.mcp.json` from the project root. After `pip install
-e ".[mcp]"`, the tools appear as `mcp__flaky-autopsy__flaky_run_autopsy`,
etc. Confirm with `/mcp` inside Claude Code.

> The command `python -m agent.mcp_server` requires the `agent` package to be
> importable — either `pip install -e .` first, or run Claude Code from this
> repo's root.

### Claude Desktop

Add the server to your `claude_desktop_config.json`:

- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "flaky-autopsy": {
      "command": "/absolute/path/to/python",
      "args": ["-m", "agent.mcp_server"],
      "cwd": "/absolute/path/to/flaky-test-autopsy-agent",
      "env": {
        "LLM_API_KEY": "sk-...",
        "GITHUB_TOKEN": "ghp-...",
        "FLAKY_USE_DOCKER": "0"
      }
    }
  }
}
```

Use the **absolute** path to the Python interpreter that has the package
installed (`which python` after `pip install -e ".[mcp]"`). Restart Claude
Desktop; the tools appear with a 🔌 icon.

### Trying it without credentials

`FLAKY_DRY_RUN=1` stubs the LLM and skips push/PR, so the stress + autopsy +
git tools work end-to-end with no `LLM_API_KEY` and no `GITHUB_TOKEN`. Use
this to verify the MCP wiring before adding secrets.

---

## Which surface should I use?

- **You want Claude to explain / plan a flaky-test investigation** → Agent
  Skill (`SKILL.md`). No code runs; Claude just reasons.
- **You want a quick one-shot run from the Claude Code prompt** → slash
  command (`/flaky-autopsy-stress` first, then `/flaky-autopsy`).
- **You want Claude to own the whole investigation autonomously** → delegate
  to the subagent (`.claude/agents/flaky-autopsy.md`).
- **You want structured, reusable tool calls from Claude Desktop or another
  MCP client** → MCP server.

## Security reminders

- Secrets (`GITHUB_TOKEN`, `LLM_API_KEY`) live only in the environment —
  never in `.mcp.json`, `SKILL.md`, or a committed `.env`. The MCP server's
  `flaky_show_config` tool deliberately returns only `has_github_token` /
  `has_llm_api_key` booleans, never the values.
- For untrusted repos, set `FLAKY_USE_DOCKER=1` so a malicious test cannot
  reach the host. On an ephemeral CI runner, host mode (`0`) is safe.
- If a token was pasted into chat by accident, revoke it immediately at
  https://github.com/settings/tokens and rotate — do not rely on deleting the
  message.
