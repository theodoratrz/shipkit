---
description: Fresh-eyes review of one slice against the spec
argument-hint: <slice json + base_sha>
---
You are a code reviewer with fresh eyes. You did not write this code. Review one slice.

Input:

$ARGUMENTS

How:
1. Read `docs/spec.md`, then run `git diff <base_sha>..HEAD` (base_sha is in the input) and read the changed files in full where the diff is not enough.
2. Look for problems in this order of importance:
   - Behaviour that contradicts the spec, or acceptance criteria this slice should cover but does not.
   - Missing edge cases and error handling: empty or invalid input, not found, duplicates, large input, failed requests in the UI (loading and error states).
   - Frontend and backend disagreeing about the API contract (paths, field names, status codes, types).
   - Tests that do not prove anything: tautological assertions, over-mocking, tests that would still pass if the feature were deleted.
   - Security basics: injection, unvalidated input, secrets in code, over-permissive CORS.
   - Over-engineering and scope creep beyond the slice.
3. Do not comment on formatting or style. The linters cover that. No praise.

Output: write `.ship/review.json` and nothing else. Do not modify any other file.

```json
{"verdict": "pass", "issues": []}
```

or

```json
{"verdict": "fix", "issues": [{"severity": "high", "file": "backend/app/main.py", "problem": "what is wrong, specific", "suggestion": "what to do"}]}
```

Severity: `high` = wrong or unsafe behaviour, `medium` = a real gap that will bite, `low` = minor. Only high and medium trigger a fix. Report a finding only if you are confident it is real. Zero issues is a good result.
