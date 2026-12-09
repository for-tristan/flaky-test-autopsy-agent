## Summary

<!-- What this PR changes and why. -->

## Type

- [ ] Bug fix
- [ ] New feature
- [ ] Refactor / docs
- [ ] Breaking change (CLI / MCP tool surface / skill contract)

## Checks

- [ ] `python scripts/validate_skill_bundle.py` passes
- [ ] `python -m py_compile agent/*.py` passes
- [ ] `pytest -q` passes
- [ ] If I touched `commands/` or `agents/`, I ran `bash scripts/sync_commands.sh`
      and the `.claude/` mirror matches
- [ ] No secrets, `.env`, `__pycache__/`, or `./flaky-debug/` output committed
- [ ] Version bumped in all four places if needed (`pyproject.toml`,
      `plugin.json`, `marketplace.json`, `SKILL.md` `metadata.version`) and a
      `CHANGELOG.md` entry added

## Notes for review

<!-- Anything a reviewer should look at closely: security model changes,
     sandbox behavior, LLM prompt changes, etc. -->
