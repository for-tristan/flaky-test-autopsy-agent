#!/usr/bin/env bash
# Sync the canonical plugin commands/agents into the project-local .claude/
# discovery dirs so the slash commands work BOTH when this repo is installed as
# a Claude Code plugin (reads commands/ + agents/) AND when it is opened
# directly as a project (reads .claude/commands/ + .claude/agents/).
#
# Canonical source:  commands/*.md  and  agents/*.md   (plugin layout)
# Synced copy:        .claude/commands/*.md  .claude/agents/*.md
#
# Run after editing any command/agent file:
#     bash scripts/sync_commands.sh
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

mkdir -p "$root/.claude/commands" "$root/.claude/agents"

shopt -s nullglob
for f in "$root"/commands/*.md; do
  cp "$f" "$root/.claude/commands/$(basename "$f")"
done
for f in "$root"/agents/*.md; do
  cp "$f" "$root/.claude/agents/$(basename "$f")"
done

echo "synced commands/*.md -> .claude/commands/  and  agents/*.md -> .claude/agents/"
