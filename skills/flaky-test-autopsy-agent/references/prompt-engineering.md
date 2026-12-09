# Prompt Engineering

How the LLM patch prompt is built, and how to tune it for a new language or
runtime.

## The two prompts

### System prompt (`agent/llm_patch.py: SYSTEM_PROMPT`)

Sets the persona (expert SRE performing a flaky-test autopsy), lists the
common root-cause categories, and constrains the output to a strict JSON
schema. The schema is:

```json
{
  "root_cause": "<one or two paragraphs>",
  "explanation": "<what the patch changes and why>",
  "affected_files": ["path/to/file", "..."],
  "confidence": "low" | "medium" | "high",
  "patch_diff": "<unified git diff>"
}
```

Why JSON and not free-form diff? Two reasons:

1. **Parseability.** `parse_llm_response` can recover the diff even if the
   model wraps it in a ```diff fence or adds preamble. Free-form diffs force
   us to guess where the diff starts and stops.
2. **Metadata.** `root_cause`, `explanation` and `confidence` go into the PR
   body verbatim, so reviewers see *why* the patch exists, not just *what*
   it changes.

### User prompt (`agent/llm_patch.py: build_user_prompt`)

Assembles the evidence in a fixed order:

1. The flaky test name + verdict + flakiness ratio.
2. A representative stack trace (extracted by `_extract_stack_trace`).
3. The full test file (truncated to 16k chars).
4. Each implementation file the test imports (truncated, capped at 5).
5. The last 5 commits touching any of those files, with `--stat` diffs.
6. A `git blame` excerpt of the test file's first 60 lines.

The order matters: the model sees the *symptom* first, then the *evidence*,
then is asked to act. This mirrors how a human SRE triages.

## Tuning for a new runtime

The defaults are tuned for JS/TS/Python. To add good support for another
runtime (Go, Rust, Java), change two things:

### 1. Test-file detection (`agent/git_autopsy.py: _TEST_FILE_CANDIDATES`)

The regex decides which files `guess_test_file` will consider. Add patterns
for the new runtime, e.g.:

```python
r".*_test\.go$"           # Go
r".*Test\.java$"          # JUnit
r".*\.rs$" with "test"    # Rust
```

### 2. Import graph (`agent/git_autopsy.py: collect_impl_files`)

The regexes that find local imports determine which production code lands in
the prompt. Add the runtime's import syntax, e.g. for Go:

```python
re.compile(r"""^import\s+\(?\s*["']([^"']+)["']""", re.MULTILINE)
```

You do **not** need to change the LLM prompt text itself -- the model is
general enough across languages once it can *see* the right files.

## Common prompt failure modes and fixes

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| LLM returns empty `patch_diff` | Not enough context | Increase `MAX_FILE_BYTES` in `git_autopsy.py`, or add more impl files |
| LLM returns a diff that doesn't apply | Model invented file paths | The orchestrator already aborts on `git apply` failure; rerun and inspect the autopsy report |
| LLM weakens the assertion instead of fixing the race | Prompt not specific enough | The system prompt already forbids this; if it persists, lower `temperature` to 0.0 |
| Patch fixes flakiness but breaks other tests | Scope too narrow | Increase `verify_runs` to 100; consider running the *full suite* once post-patch |

## Cost and token budget

Rough token costs (Claude 3.5 Sonnet, typical small test):

| Stage | Tokens (in+out) | Notes |
| --- | --- | --- |
| Stress loop | 0 | Pure local execution |
| Git autopsy | 0 | Pure local execution |
| LLM patch | ~8-15k input, ~1-2k output | Dominated by impl file contents |
| Verify loop | 0 | Pure local execution |

So the marginal cost per autopsy is one LLM call. With `stress_runs=50` and
`verify_runs=50` the compute cost is ~100 test executions, which for a unit
test is seconds; for an integration test it can be minutes. That is why the
classifier runs *before* the LLM call -- it's also a cost gate.
