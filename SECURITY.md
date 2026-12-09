# Security Policy

The Flaky Test Autopsy Agent clones repositories and runs their test suites
under stress, applies LLM-generated patches, and opens Pull Requests. Because
it executes code you do not control, its security model is the most important
thing to get right. This document describes that model, the controls the agent
enforces, and how to report a vulnerability.

## Supported versions

| Version | Supported |
| --- | --- |
| 0.2.x | yes |
| < 0.2.0 | no |

## Reporting a vulnerability

Please **do not** open a public GitHub issue for security problems. Use GitHub's
private vulnerability reporting:

1. Go to `https://github.com/for-tristan/flaky-test-autopsy-agent/security/advisories/new`
2. Click **Report a vulnerability**.
3. Describe the issue, the affected component (`agent/`, the webhook receiver,
   the MCP server, the skill bundle, or the sandbox), and a reproduction.

We aim to acknowledge within 72 hours. If you do not have GitHub access,
contact the maintainer through any channel listed in [SUPPORT.md](SUPPORT.md)
and mark the subject `[SECURITY]`.

## The security model

The agent handles two classes of untrusted input:

1. **The repository under test** — its test code runs on your host or in a
   sandbox. A malicious or buggy test can try to read files, exfiltrate
   secrets, or hang the runner.
2. **LLM output** — the generated patch is text the model produced; it is
   applied to a git checkout and must not be trusted blindly.

The controls below address both.

### Secrets never touch disk or chat

- `LLM_API_KEY` and `GITHUB_TOKEN` are read **only** from the process
  environment (or a `.env` you keep local and gitignored). They are never
  written into `.mcp.json`, `SKILL.md`, or any committed config.
- The MCP tool `flaky_show_config` returns only `has_llm_api_key` /
  `has_github_token` booleans — never the values. Nothing else in the runtime
  logs a token.
- The webhook receiver verifies the GitHub payload signature before doing any
  work (see below), so a forged event cannot trigger a clone-and-run.

### Untrusted test code runs isolated

- `FLAKY_USE_DOCKER=1` (the **default**) runs the test suite inside a Docker
  container built from the bundled `Dockerfile` (node + python + git, no host
  mounts of your home directory). Use this whenever the repository under test
  is not fully trusted — which is almost always.
- `FLAKY_USE_DOCKER=0` (host mode) is intended only for **ephemeral CI
  runners** that are discarded after the job. Never use host mode on a
  long-lived machine for a repo you do not own.

### Patches are validated before they ship

- Every LLM patch is applied with `git apply` in **strict** mode — git's own
  validation rejects malformed or context-mismatched hunks, so a broken patch
  never silently lands.
- After applying, the stress loop runs again (default 50×) and the agent opens
  a PR **only** if the flakiness is eliminated. A patch that does not fix the
  test is discarded, not pushed.
- The agent **never** force-pushes, **never** merges, and **never** pushes to
  `main`. It opens a Pull Request for a human to review and merge.

### Webhook signature verification

The `/github-webhook` endpoint verifies `X-Hub-Signature-256` with a
constant-time HMAC-SHA256 comparison against the `FLAKY_WEBHOOK_SECRET` you
configure. Requests with a missing or mismatched signature are rejected with
`401` and logged. **Always set `FLAKY_WEBHOOK_SECRET`** to the secret you
configure on the GitHub webhook side; without it the receiver accepts unsigned
events, which defeats the purpose.

## Hardening checklist for production

- [ ] Set `FLAKY_WEBHOOK_SECRET` and use the same value on the GitHub webhook.
- [ ] Run with `FLAKY_USE_DOCKER=1` for any repo you did not write.
- [ ] Store `LLM_API_KEY` / `GITHUB_TOKEN` as GitHub Actions secrets or an env
      manager — never committed in the repo.
- [ ] Give `GITHUB_TOKEN` the minimum scopes (repo `contents: write` for
      branches + PRs is enough; no `admin`).
- [ ] Serve the webhook receiver over TLS (reverse proxy or GitHub's HTTPS
      webhook delivery).
- [ ] Rotate the webhook secret and tokens on any personnel change.

## What is NOT in scope

- **Your test's actual bugs.** A test that fails 50/50 is classified
  `consistently_failing` and left for a human; the agent does not attempt
  fixes it cannot verify.
- **The LLM provider's own security** (prompt injection from the test source
  into the model). The agent feeds the model test source and git history; a
  hostile repo could attempt prompt injection. Mitigation: the model's output
  is only ever a diff applied by `git apply` (no shell execution of LLM text),
  and the result is re-verified, so the blast radius is "a bad patch that
  fails verification and is discarded."
- **The Docker daemon itself.** Keep your Docker installation patched.
