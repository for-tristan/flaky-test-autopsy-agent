---
description: Run the autopsy in DRY_RUN mode (stubbed LLM, no push, no PR) to validate the sandbox + stress loop setup
argument-hint: <repo path> "<test command>" [--stress-runs N] [--no-docker]
allowed-tools: Bash, Read
---

# /flaky-autopsy-dry-run

Run the entire pipeline with `FLAKY_DRY_RUN=1`: the LLM is stubbed (no API
key needed, no tokens spent), and the push + PR steps are skipped. Use this
**first** on any new repo to confirm the sandbox, clone, and stress loop work
before running the real thing.

## Arguments

Parse `$ARGUMENTS` as:

- **repo** (required): local path or git URL. Default to cwd if omitted.
- **test command** (required): the exact isolated test command, quoted.
- **--stress-runs N** (optional, default `10` — a dry run is for plumbing
  validation, not for a confident flakiness verdict).
- **--no-docker** (optional): run on the host.

## What to do

1. If `repo` or `test command` is missing, ask for both.
2. Run from the project root with the dry-run flag:
   ```bash
   FLAKY_DRY_RUN=1 FLAKY_OPEN_PR=0 python -m agent.cli run \
     --repo "$REPO" \
     --test "$TEST_CMD" \
     --stress-runs "$RUNS" \
     --verify-runs "$RUNS" \
     --no-pr \
     --no-docker
   ```
   `--no-docker` is the safe default for a dry run: it avoids needing a Docker
   daemon and confirms the host can run the test command at all.
3. Check that each stage completed without an unhandled exception:
   - clone / checkout succeeded
   - stress loop ran the test `N` times and returned a verdict
   - the stub LLM returned an empty patch (expected — dry run does not fix
     anything)
4. Report which stages passed. If any stage failed, show the error and point
   the user at `references/troubleshooting.md` for the common causes (Docker
   daemon missing, sandbox image pull failure, per-run timeout too short,
   test command not isolated).
5. Once the dry run is green, tell the user they can proceed to
   `/flaky-autopsy` (real LLM + PR) or `/flaky-autopsy-stress` (cheap
   classification) with confidence that the plumbing works.

## What dry run does NOT validate

- The LLM prompt and patch quality (the stub returns an empty patch).
- The `git push` + PR-open path (skipped).
- Docker isolation (skipped when `--no-docker`).

After a green dry run, the first real run should still use `--stress-runs 10`
before escalating to 50.
