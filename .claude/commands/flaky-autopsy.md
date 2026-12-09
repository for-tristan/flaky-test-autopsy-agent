---
description: Run a full flaky-test autopsy (stress → autopsy → LLM patch → verify → PR) on a repo + test
argument-hint: <repo path or URL> "<test command>" [--commit SHA] [--stress-runs N] [--no-docker]
allowed-tools: Bash, Read, Write
---

# /flaky-autopsy

Run the complete Flaky Test Autopsy Agent pipeline end-to-end against the repo
and test the user specified. This is the full lifecycle: reproduce under
stress → classify → gather git evidence → generate an LLM patch → apply →
re-verify under stress → open a self-healing PR.

## Arguments

The user typed after the command is in `$ARGUMENTS`. Parse it as:

- **repo** (required): a local path (`./my-repo`) or a git URL. If omitted,
  use the current working directory.
- **test command** (required): the exact shell command that runs the one test
  in isolation, e.g. `"pytest tests/test_foo.py::test_bar"` or
  `"npm test -- -t 'adds numbers'"`. It must be quoted because it contains
  spaces / special characters.
- **--commit SHA** (optional, default `HEAD`): the commit to check out before
  stressing. Omit for the working tree as-is on a local path.
- **--stress-runs N** (optional, default from `FLAKY_STRESS_RUNS` or `50`).
- **--no-docker** (optional): run tests on the host instead of in a Docker
  sandbox. Only safe on an ephemeral CI runner or a throwaway container.

## What to do

1. If `repo` and `test command` are missing, ask the user for both. Do not
   guess a test command — running the wrong command wastes a full stress loop.
2. Construct and run the CLI:
   ```bash
   python -m agent.cli run \
     --repo "$REPO" \
     --test "$TEST_CMD" \
     --commit "$COMMIT" \
     --stress-runs "$RUNS" \
     --verify-runs "$RUNS" \
     $DOCKER_FLAG
   ```
   Run it from the `flaky-test-autopsy-agent` project root (where
   `agent/cli.py` lives) so the import resolves.
3. If the verdict is `stable`, tell the user the test did not fail in
   `N` runs — there is nothing to autopsy, and stop.
4. If the verdict is `consistently_failing`, tell the user this is a real bug,
   not flakiness, and stop. The agent refuses to guess a fix for a hard
   failure; suggest a normal debugging session instead.
5. If the verdict is `flaky`, the agent proceeds to autopsy + patch + verify.
   Report the outcome summary it prints: `failures_before → failures_after`,
   the root cause, the affected files, and the PR URL (if one was opened).
6. **Safety:** if no `GITHUB_TOKEN` is set in the environment, the agent will
   apply + verify the patch locally but skip the push and PR. Tell the user
   this happened and how to set the token (env var, never hardcoded).

## First-time users

Always recommend a dry run first on an unfamiliar repo:
`/flaky-autopsy-dry-run` — it stubs the LLM and skips push/PR so the user can
confirm the stress loop + sandbox work before spending LLM tokens.
