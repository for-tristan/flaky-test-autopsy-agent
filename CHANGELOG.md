# Changelog

All notable changes to the Flaky Test Autopsy Agent are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-11-17

### Added
- Claude Code plugin layer: `.claude-plugin/plugin.json`, `marketplace.json`,
  and `icon.png` — the repo is now installable via
  `claude plugin marketplace add` + `claude plugin install`.
- `scripts/validate_skill_bundle.py`: conformance checker for the Agent Skills
  spec (name = dir, description ≤ 1024, no `.claude-plugin/` in the bundle,
  cited references resolve, no edit residue).
- `scripts/sync_commands.sh`: mirrors `commands/` → `.claude/commands/` and
  `agents/` → `.claude/agents/` so slash commands work both plugin-scoped and
  direct-repo.
- Community and health files: `SECURITY.md`, `SUPPORT.md`, `USER-GUIDE.md`,
  `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `AGENTS.md`, `CHANGELOG.md`.
- GitHub issue templates (bug report, feature request) and a pull-request
  template.
- `license: MIT` and `metadata.version` to the SKILL.md frontmatter.

### Changed
- Restructured into a proper plugin: SKILL.md and `references/` moved into
  `skills/flaky-test-autopsy-agent/` (skill bundle, name matches dir).
- Slash commands moved to `commands/` (plugin root, plugin-scoped as
  `/flaky-test-autopsy:flaky-autopsy`); subagent moved to `agents/`.
- Trimmed the SKILL.md `description` from 1018 → ~830 chars (was near the
  1024 cap).
- README, `claude-integration.md`, and SKILL.md layout updated for the plugin
  structure and the `claude plugin install` commands.
- Bumped version 0.1.0 → 0.2.0 across `pyproject.toml`, `plugin.json`,
  `marketplace.json`, and SKILL.md `metadata.version`.

### Removed
- `PUSH_INSTRUCTIONS.md` (a build-process note; not part of the published
  repo).

## [0.1.0] - 2026-11-17

### Added
- Initial release: the full flaky-test-autopsy pipeline — webhook receiver,
  Docker/local sandbox, 50× stress loop with jitter, flaky/consistent/stable
  classifier, git autopsy (blame + recent diff + import graph), LLM patch
  generation with strict `git apply`, post-patch verification, and
  self-healing PR creation.
- Anthropic Agent Skill (`SKILL.md` + `references/`).
- Claude Code slash commands (`/flaky-autopsy`, `-stress`, `-propose`,
  `-dry-run`) and a delegated subagent.
- MCP server (`agent/mcp_server.py`) exposing five tools.
- GitHub Action (`.github/workflows/autopsy.yml`) trigger.
- 48 unit tests (pytest).
