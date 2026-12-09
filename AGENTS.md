# AGENTS.md

Guidelines for AI agents (and humans) working **in this repository**. If you
are using the Flaky Test Autopsy Agent as a skill/plugin, you want
[USER-GUIDE.md](USER-GUIDE.md) instead — this file is for contributors.

## Where things live

| Path | Purpose |
| --- | --- |
| `.claude-plugin/` | Plugin manifest (`plugin.json`, `marketplace.json`, `icon.png`). Edit by hand. |
| `skills/flaky-test-autopsy-agent/` | **The skill bundle.** `SKILL.md` + `references/` + `LICENSE`. This is what Claude loads. |
| `commands/` | Canonical slash-command files (plugin-scoped). |
| `agents/` | Canonical subagent definition. |
| `.claude/commands/`, `.claude/agents/` | **Mirror** of `commands/` + `agents/` for direct-repo dev use. Generated — do not edit. |
| `agent/` | The Python runtime package. |
| `scripts/` | `stress_loop.sh` (sandbox), `sync_commands.sh`, `validate_skill_bundle.py`. |
| `tests/` | pytest unit tests. |

## Before you commit, always

```bash
python scripts/validate_skill_bundle.py   # skill bundle conforms to the spec
python -m py_compile agent/*.py           # runtime compiles
pytest -q                                 # 48 tests pass
```

If any of these fail, fix before committing. Do not commit with the validator
failing — it is the gate that keeps the plugin installable.

## Rules that will bite you

- **Never put `.claude-plugin/` inside `skills/flaky-test-autopsy-agent/`.**
  The plugin manifest lives at the repo root; a skill bundle carrying a
  plugin manifest is rejected by the uploader.
- **The frontmatter `name` must equal the skill directory name**
  (`flaky-test-autopsy-agent`). If you rename the skill, rename the directory
  too.
- **`description` ≤ 1024 chars** (the validator warns at > 900). Keep it
  "what + when" and keyword-rich.
- **Slash commands:** edit `commands/*.md`, then run
  `bash scripts/sync_commands.sh` to mirror into `.claude/commands/`. Never
  edit the `.claude/` copies.
- **References one level deep** from `SKILL.md` (under
  `skills/flaky-test-autopsy-agent/references/`). Every backticked
  `references/<x>.md` cited in `SKILL.md` must exist.
- **Version is single-sourced across four files** — bump them together:
  `pyproject.toml`, `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`
  (`metadata.version`), and `SKILL.md` frontmatter (`metadata.version`). Add a
  `CHANGELOG.md` entry.

## Do not

- Commit `.env`, `__pycache__/`, `.pytest_cache/`, or anything under
  `./flaky-debug/`.
- Hardcode `LLM_API_KEY` / `GITHUB_TOKEN` anywhere — env only.
- Run the runtime against an untrusted repo with `FLAKY_USE_DOCKER=0` on a
  long-lived machine (host mode is for ephemeral CI runners only — see
  [SECURITY.md](SECURITY.md)).
