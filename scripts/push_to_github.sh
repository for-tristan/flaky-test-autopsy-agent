#!/usr/bin/env bash
# push_to_github.sh -- push this repo to your GitHub.
#
# SECURITY: this script never reads, stores, or logs your GitHub token.
# Authentication is handled entirely by git's own credential prompt,
# so the token lives only in git's memory (and your OS keychain if you
# have a credential helper configured).
#
# Pre-requisites (do these in your browser FIRST):
#   1. Revoke any previously-pasted token at https://github.com/settings/tokens
#   2. Create a FRESH token (classic) with scopes: repo, workflow
#   3. Create an EMPTY repo on GitHub (no README, no .gitignore, no license):
#        https://github.com/new
#      Name it e.g. flaky-test-autopsy-agent
#
# Then run:
#   bash scripts/push_to_github.sh https://github.com/<your-name>/flaky-test-autopsy-agent.git
#
# When git prompts:
#   Username for 'https://github.com': <your GitHub username>
#   Password for 'https://...':         <paste your FRESH token>
#
# Alternative (SSH, if you have an SSH key on GitHub):
#   bash scripts/push_to_github.sh git@github.com:<your-name>/flaky-test-autopsy-agent.git
set -euo pipefail

REMOTE_URL="${1:-}"
if [ -z "$REMOTE_URL" ]; then
  echo "usage: $0 <remote-url>" >&2
  echo "  e.g. $0 https://github.com/your-name/flaky-test-autopsy-agent.git" >&2
  echo "   or  $0 git@github.com:your-name/flaky-test-autopsy-agent.git" >&2
  exit 2
fi

# Resolve the repo root (this script lives in scripts/).
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

if [ ! -d "$REPO_DIR/.git" ]; then
  echo "error: $REPO_DIR is not a git repository" >&2
  exit 1
fi

echo "Repo:  $REPO_DIR"
echo "Remote: $REMOTE_URL"
echo

# Reset the remote so re-running after a URL change just works.
git remote remove origin 2>/dev/null || true
git remote add origin "$REMOTE_URL"

echo "Pushing main -> origin/main ..."
echo "(git will prompt for your GitHub username + token; the token is NOT"
echo " stored by this script.)"
echo
git push -u origin main

echo
echo "Done. View your repo at:"
# Best-effort: print a clickable https URL.
case "$REMOTE_URL" in
  git@github.com:*) echo "  https://${REMOTE_URL#git@github.com:}" ;;
  *)                echo "  $REMOTE_URL" ;;
esac
