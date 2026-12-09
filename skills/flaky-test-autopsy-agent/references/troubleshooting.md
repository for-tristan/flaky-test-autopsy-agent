# Troubleshooting

The design doc lists four engineering challenges. Here they are, with the
concrete mitigation this agent ships.

## 1. False positives (env error misread as flakiness)

**Symptom:** the agent opens a PR for a test that was failing because the CI
runner was out of memory, not because of a race condition.

**Mitigation:** the classifier (`cfg.is_flaky`) requires `0 < failures <
total`. An OOM kills the test 50/50, which is classified
`consistently_failing` and skipped. The agent only acts on tests that pass
*some* of the time under stress.

**If it still misfires:** check `stress.representative_stack_trace` in the PR
body. If you see `MemoryError` / `OOMKilled` / `Cannot allocate memory`,
that's environmental -- the test was borderline on memory and the 50x loop
pushed it over. Raise `FLAKY_MEMORY_LIMIT` or fix the memory leak in the test.

## 2. Cost management

**Symptom:** CI bill spikes because the agent runs 50x on every PR.

**Mitigations (all on by default or trivially settable):**

- The agent only triggers on `workflow_run` failures, not on every push.
- The classifier gates the expensive LLM call -- a test that fails 50/50 is
  skipped before the LLM is invoked.
- `FLAKY_STRESS_RUNS` and `FLAKY_VERIFY_RUNS` are tunable. For a first pass
  on a noisy repo, set both to `10` to get a 5x cost reduction.
- For GitHub-Action mode, the `concurrency` block in
  `.github/workflows/autopsy.yml` cancels duplicate runs for the same
  `workflow_run.id`.

**Hard cost cap:** set `FLAKY_OPEN_PR=0`. The agent still runs the autopsy
and applies the patch locally, but never opens a PR. Useful for a dry-run
week to see how often it would have fired.

## 3. Sandbox security

**Symptom:** worried a malicious test in a PR could escape the sandbox.

**Mitigations:**

- In self-hosted mode, `FLAKY_USE_DOCKER=1` (default) puts every test run in
  an ephemeral container with a memory cap and optional CPU quota. The
  container is removed after each run.
- In GitHub-Action mode, `FLAKY_USE_DOCKER=0` is safe because the GitHub
  runner itself is ephemeral and thrown away after the job.
- The webhook receiver supports HMAC signature verification. Set
  `FLAKY_WEBHOOK_SECRET` to your GitHub webhook secret to reject forged
  events.

**Never** run the agent with `FLAKY_USE_DOCKER=0` on a long-lived host you
care about. A test that does `rm -rf /` would succeed.

## 4. Patch doesn't apply

**Symptom:** `apply_patch` returns False, autopsy report says
"Patch failed to apply".

**Cause:** the LLM hallucinated a file path or edited a line that doesn't
exist in the current checkout.

**Mitigation:** `git apply --whitespace=nowarn` is already strict. The
orchestrator aborts cleanly and the autopsy report still contains the
`root_cause` and `explanation`, so a human can write the patch by hand from
the diagnosis. To retry with a fresh LLM sample, rerun the CLI -- the
temperature is 0.2 so the sample will differ slightly.

## 5. Stress loop never reproduces the failure

**Symptom:** `stress.verdict == "stable"` but CI keeps failing.

**Causes & fixes:**

- **Jitter too small.** Bump `FLAKY_JITTER_MAX_SEC` to 5 to widen timing
  windows.
- **Race needs more iterations.** Some races need 200+ runs to surface. Set
  `FLAKY_STRESS_RUNS=200`.
- **Race needs concurrency, not repetition.** If the test passes when run
  alone but fails when run alongside others, the stress loop (which runs the
  test in isolation) won't catch it. You need `pytest-xdist` with `-n auto`
  inside the test command, or run the whole suite instead of one test.
- **Race is environmental.** The CI runner has different CPU count, memory,
  or kernel than your stress sandbox. Set `FLAKY_CPU_THROTTLE_PERCENT=50`
  and `FLAKY_MEMORY_LIMIT=512m` to mimic a constrained CI runner.

## 6. LLM returns unparseable JSON

**Symptom:** `parse_llm_response` returns `confidence=low, root_cause=unparseable`.

**Mitigation:** the parser already strips ```json fences and finds the first
balanced `{...}`. If it still fails, the model is likely returning prose.
Lower `FLAKY_LLM_TEMPERATURE` to 0.0, and if using a smaller model, switch
to a stronger one (`FLAKY_LLM_MODEL`).

## 7. PR opens but the fix doesn't actually work

**Symptom:** the PR's `failures_after` is 0 in the report, but CI fails again
after merge.

**Cause:** the verify loop ran the test in isolation, but the merged code
runs the test in a suite context where a different test pollutes shared
state first.

**Mitigation:** change the verify step to run the *whole suite*, not just
the flaky test. In the CLI:

```bash
flaky-autopsy run --test "pytest tests/" --test "pytest tests/test_flaky.py::test_x" ...
```

The first `--test` becomes the verify command. (Or extend the orchestrator
to take a separate `verify_command` -- see `references/architecture.md` for
the extension seam.)
