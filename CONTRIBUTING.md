# Contributing

Thanks for considering a contribution. This repo is a Claude Code plugin that
ships a Python runtime; the tooling below keeps the skill bundle conformant to
the Agent Skills spec and the plugin installable.

## Development setup

```bash
git clone https://github.com/for-tristan/flaky-test-autopsy-agent.git
cd flaky-test-autopsy-agent
pip install -e ".[dev]"        # core + dev deps (pytest, etc.)
pytest -q                       # 48 unit tests
```

## The non-negotiables (enforced by the validator)

Before you push, run:

```bash
python scripts/validate_skill_bundle.py
```

It checks the rules the Agent Skills spec and the Claude Code plugin format
require. The ones most likely to bite you:

- **`name` must equal the skill directory name.** The skill lives at
  `skills/flaky-test-autopsy-agent/SKILL.md`; the frontmatter `name` must be
  `flaky-test-autopsy-agent`.
- **`description` ≤ 1024 chars** (warns at > 900). Keep it keyword-rich and
  describe *what* + *when*.
- **No `.claude-plugin/` inside the skill bundle.** The plugin manifest lives
  at the repo root, never under `skills/`.
- **Every backticked `references/<x>.md` / `scripts/<x>.sh` cited in SKILL.md
  must exist** in the bundle.
- **No edit residue** — no `TODO`/`FIXME`/`XXX`, merge markers, or unresolved
  `{{slots}}` in shipped files.

## Editing slash commands or the subagent

The canonical files are in `commands/` and `agents/` (plugin-scoped when
installed). `.claude/commands/` and `.claude/agents/` are mirrors for
direct-repo use. **Edit the canonical files, then sync:**

```bash
# edit commands/flaky-autopsy.md ...
bash scripts/sync_commands.sh      # copies commands/*.md -> .claude/commands/
```

Never edit the `.claude/` copies directly — the next sync overwrites them.

## Editing the skill

Edit `skills/flaky-test-autopsy-agent/SKILL.md` and the files in
`skills/flaky-test-autopsy-agent/references/`. Keep references **one level
deep** from `SKILL.md` (the spec recommends this). Use progressive disclosure:
`SKILL.md` names each reference and the trigger that makes loading it
mandatory; the body stays under ~500 lines.

## Editing the Python runtime

The package is `agent/` (`config.py`, `models.py`, `webhook.py`, `sandbox.py`,
`stress_loop.py`, `git_autopsy.py`, `llm_patch.py`, `github_pr.py`,
`orchestrator.py`, `cli.py`, `mcp_server.py`). Add or update a unit test under
`tests/` for any behavior change. Run `python -m py_compile agent/*.py` and
`pytest -q` before committing.

## Versioning

Version is single-sourced across four places — bump all of them together:

1. `pyproject.toml` (`version`)
2. `.claude-plugin/plugin.json` (`version`)
3. `.claude-plugin/marketplace.json` (`metadata.version`)
4. `skills/flaky-test-autopsy-agent/SKILL.md` frontmatter (`metadata.version`)

Follow SemVer: patch for fixes, minor for additive features, major for
breaking changes to the CLI/MCP tool surface or the skill contract. Add a line
to [CHANGELOG.md](CHANGELOG.md) under `[Unreleased]`.

## Pull requests

- Branch from `main`; keep PRs focused.
- Run `python scripts/validate_skill_bundle.py && pytest -q` before pushing.
- If you touched `commands/` or `agents/`, confirm `bash scripts/sync_commands.sh`
  was run and the `.claude/` mirror matches.
- Fill in the PR template (tests pass, validator pass, version bumped if
  needed, changelog updated).
- Do not commit secrets, `.env`, `__pycache__/`, or the debug output under
  `./flaky-debug/`.

## Code of conduct

By participating you agree to uphold the [Code of Conduct](CODE_OF_CONDUCT.md).
