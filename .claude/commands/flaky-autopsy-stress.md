---
description: Stress-test a test N times to reproduce a flaky failure and classify it (no patch, no PR)
argument-hint: <repo path> "<test command>" [--commit SHA] [--runs N] [--no-docker]
allowed-tools: Bash, Read
---

# /flaky-autopsy-stress

Run **only the stress loop** — reproduce the failure and classify it — without
generating a patch or opening a PR. Use this as the first, cheap diagnostic
step: it answers "is this test actually flaky?" before spending LLM tokens on
an autopsy.

## Arguments

Parse `$ARGUMENTS` as:

- **repo** (required): local path or git URL. Default to cwd if omitted.
- **test command** (required): the exact isolated test command, quoted.
- **--commit SHA** (optional, default `HEAD`).
- **--runs N** (optional, default `10` for a fast first signal — escalate to
  `50` once flakiness is suspected).
- **--no-docker** (optional): run on the host.

## What to do

1. If `repo` or `test command` is missing, ask for both.
2. Run the stress loop directly via a small Python invocation from the project
   root, or via the CLI with patch/PR disabled:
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
   Setting `--verify-runs 0` and `--no-pr` ensures the run stops right after
   classification.
3. Read the `verdict` the agent prints and interpret it for the user:
   - `stable` — 0 failures out of N. The test is not currently flaky. Suggest
     raising `--runs` or adding jitter (`FLAKY_JITTER_MAX_SEC`) if they are
     confident it is flaky.
   - `consistently_failing` — every run failed. This is a real bug, not
     flakiness. Stop and recommend normal debugging.
   - `flaky` — some runs failed, some passed. This is the signal the full
     autopsy needs. Offer to continue with `/flaky-autopsy` or
     `/flaky-autopsy-propose`.
4. Show the `first_failure_log` / `representative_stack_trace` excerpt the
   stress loop captured — it is the single most useful clue for the user.

## When to use this command instead of /flaky-autopsy

- The user is not yet sure the test is flaky and wants a fast confirmation.
- The user wants to tune `--runs` / jitter to maximize reproduction rate
  before paying for an LLM call.
- The repo has no `LLM_API_KEY` configured and they only want the
  reproduction half.
