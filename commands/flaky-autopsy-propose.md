---
description: Draft an LLM patch for a flaky test (gather evidence + propose fix) without applying or opening a PR
argument-hint: <repo path> "<test command>" [--commit SHA] [--stress-runs N] [--no-docker]
allowed-tools: Bash, Read, Write
---

# /flaky-autopsy-propose

Run stress + git autopsy + LLM patch generation, then **stop** — do not apply
the patch, do not verify, do not open a PR. The proposed patch is written to
disk for the user to review. Use this when the user wants to see and approve a
fix before anything touches their branch.

## Arguments

Parse `$ARGUMENTS` as:

- **repo** (required): local path or git URL. Default to cwd if omitted.
- **test command** (required): the exact isolated test command, quoted.
- **--commit SHA** (optional, default `HEAD`).
- **--stress-runs N** (optional, default `50`).
- **--no-docker** (optional): run on the host.

## What to do

1. Confirm `LLM_API_KEY` (or `ANTHROPIC_API_KEY`) is set in the environment.
   If it is not, stop and tell the user — this command calls the real LLM and
   cannot fall back to the stub.
2. If `repo` or `test command` is missing, ask for both.
3. Run the pipeline with the PR disabled and verification skipped, but the LLM
   enabled. From the project root:
   ```bash
   FLAKY_OPEN_PR=0 python -m agent.cli run \
     --repo "$REPO" \
     --test "$TEST_CMD" \
     --commit "$COMMIT" \
     --stress-runs "$RUNS" \
     --verify-runs 0 \
     --no-pr \
     $DOCKER_FLAG
   ```
4. The orchestrator prints the root cause, the explanation, the affected
   files, and the patch diff. Capture the patch diff and write it to a file
   the user can review:
   ```bash
   # write the captured diff to download/ for handoff
   ```
   Write it to `/home/z/my-project/download/<test-name>.proposed.patch` so the
   user can inspect or `git apply` it themselves.
5. Summarize for the user: the root cause in plain language, the confidence
   level (`low` / `medium` / `high`), the affected files, and the patch file
   path. If confidence is `low`, say so explicitly and recommend a manual
   review rather than proceeding.
6. Offer the next step: `/flaky-autopsy` to apply + verify + open a PR, or
   `git apply <patch-file>` if they want to apply it themselves.

## Why this command exists

It decouples "draft a fix" from "ship a fix". The full `/flaky-autopsy` applies
the patch and pushes a branch in one shot; this command lets the user review
first, which is the right default for repos they do not own or for patches
with `low` confidence.
