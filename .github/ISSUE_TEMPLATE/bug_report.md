---
name: Bug report
about: Something in the agent does not behave as documented
title: "[bug] "
labels: bug
---
## What happened

<!-- A short description of the problem. -->

## How to reproduce

```bash
# the exact command you ran
flaky-autopsy run --repo ./REPO --test "..." --stress-runs 50 --no-docker
# or the slash command / MCP tool you invoked
```

## What I expected

<!-- What you thought would happen. -->

## What actually happened

<!-- The classification the agent printed (stable / flaky / consistently_failing),
     any error message, and whether a PR was (or was not) opened. -->

## Environment

- `flaky-autopsy --version` (or version from `.claude-plugin/plugin.json`):
- Stress-run count (`FLAKY_STRESS_RUNS`):
- OS:
- Docker version (`docker --version`):
- `FLAKY_USE_DOCKER`: `1` / `0`
- `FLAKY_DRY_RUN`: `0` / `1`

## Debug log

<!-- With FLAKY_DEBUG=1, attach or paste the relevant tail of the file under
     ./flaky-debug/. If a PR was opened, paste the VERDICT / ROOT CAUSE /
     PATCH sections of the autopsy report. -->
