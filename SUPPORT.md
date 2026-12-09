# Support

## Before you file an issue

Run through these first — they resolve the majority of problems without a
report:

1. **Validate the wiring** with no credentials:
   ```bash
   FLAKY_DRY_RUN=1 flaky-autopsy run --repo ./your-repo \
     --test "pytest tests/test_x.py::test_y" --no-docker
   ```
   Or `/flaky-autopsy-dry-run ./your-repo "pytest tests/test_x.py::test_y"`.
   This stubs the LLM and skips push/PR, so the sandbox + stress loop +
   git autopsy are exercised end to end.

2. **Read the debug log.** With `FLAKY_DEBUG=1`, the agent writes a per-run
   transcript under `./flaky-debug/` (stress-loop stdout, classification, the
   autopsy evidence, and the LLM prompt/response). The last entry usually
   names the problem.

3. **Confirm the classification.** A test that fails `0/50` is `stable` (no
   problem); `50/50` is `consistently_failing` (a real bug, not flakiness —
   the agent deliberately skips it); only `1..49/50` is `flaky` and proceeds.
   This is working as designed, not a bug.

For known failure modes and their fixes, see
[troubleshooting.md](skills/flaky-test-autopsy-agent/references/troubleshooting.md).

## Where to get help

- **Bugs and feature requests:** GitHub Issues at
  `https://github.com/for-tristan/flaky-test-autopsy-agent/issues`. Search existing
  issues before opening a new one.
- **Security issues:** do NOT use Issues — see [SECURITY.md](SECURITY.md).
- **Reading material:** [USER-GUIDE.md](USER-GUIDE.md) for the end-to-end
  walkthrough,
  [architecture.md](skills/flaky-test-autopsy-agent/references/architecture.md)
  for internals,
  [claude-integration.md](skills/flaky-test-autopsy-agent/references/claude-integration.md)
  for setup on each Claude surface.

## What to include in a bug report

Please paste:

- The exact test command (`--test "..."`).
- `flaky-autopsy --version` (or the version from `.claude-plugin/plugin.json`).
- The classification result the agent printed (`stable` / `flaky` /
  `consistently_failing`), and the stress-run count (`FLAKY_STRESS_RUNS`).
- The relevant tail of the debug log (`FLAKY_DEBUG=1`, file under
  `./flaky-debug/`).
- If a PR was opened, the autopsy-report excerpt (VERDICT / ROOT CAUSE / PATCH
  sections).
- OS, Docker version (`docker --version`), and whether `FLAKY_USE_DOCKER` was
  `1` or `0`.

## Out of scope

- **LLM provider outages or quota errors** — take those to your provider.
- **A test that is genuinely broken** (fails 50/50) — that is your bug to fix;
  the agent correctly leaves it alone.
- **Docker installation problems** on your machine — see Docker's docs first.

## Response expectations

Issues are reviewed on a best-effort basis. Well-formed reports with the
information above get priority. There is no paid support tier.
