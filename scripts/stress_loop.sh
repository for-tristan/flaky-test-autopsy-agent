#!/usr/bin/env bash
# stress_loop.sh -- run a single test repeatedly with jitter to surface races.
#
# Usage:
#   stress_loop.sh <runs> <jitter_max_sec> <per_run_timeout_sec> -- <test_command...>
#
# Output (machine-parseable):
#   Run 1/50...
#   Failure detected on run 1
#   ...
#   Flakiness score: 8 / 50 failures
#
# Exit code is the number of failures (capped at 254) so callers can branch.
set -u  # do NOT use -e: a test failure must not abort the loop.

if [ $# -lt 4 ]; then
  echo "usage: $0 <runs> <jitter_max_sec> <per_run_timeout_sec> -- <test_command...>" >&2
  exit 2
fi

RUNS="$1"; shift
JITTER_MAX="$1"; shift
PER_RUN_TIMEOUT="$1"; shift
if [ "$1" != "--" ]; then
  echo "expected '--' separator before test command" >&2
  exit 2
fi
shift
TEST_CMD="$*"

if [ -z "$TEST_CMD" ]; then
  echo "no test command supplied after --" >&2
  exit 2
fi

# RANDOM in bash is 0..32767; scale to [0, JITTER_MAX].
jitter_sleep() {
  if [ "$JITTER_MAX" -gt 0 ]; then
    local delay=$(( (RANDOM % (JITTER_MAX + 1)) ))
    sleep "$delay"
  fi
}

FAILURES=0
for i in $(seq 1 "$RUNS"); do
  echo "Run $i/$RUNS..."
  jitter_sleep

  # Run the test, capture exit code, and bound it with `timeout`.
  timeout "$PER_RUN_TIMEOUT" bash -lc "$TEST_CMD" >/tmp/stress_run_$$.log 2>&1
  rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "Failure detected on run $i (exit=$rc)"
    FAILURES=$(( FAILURES + 1 ))
    # Keep the first failure's log around for the autopsy step.
    if [ ! -f /tmp/first_failure_$$.log ]; then
      cp /tmp/stress_run_$$.log /tmp/first_failure_$$.log
    fi
  fi
done

echo "Flakiness score: $FAILURES / $RUNS failures"

# Best-effort cleanup.
rm -f /tmp/stress_run_$$.log 2>/dev/null || true
# Cap the exit code so 255 (which bash treats as "out of range") is avoided.
[ "$FAILURES" -gt 254 ] && FAILURES=254
exit "$FAILURES"
