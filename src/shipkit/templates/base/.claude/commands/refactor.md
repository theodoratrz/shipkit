---
description: REFACTOR phase. Clean up with the tests staying green
argument-hint: <slice json or name>
---
Slice:

$ARGUMENTS

This is the REFACTOR phase. The tests are green. Improve the structure without changing behaviour.

Rules:
- Look at what this slice added: remove duplication, clarify names, delete dead code, simplify tangled logic, split functions that do two jobs.
- Keep the diff small and boring. If nothing is worth changing, change nothing. That is a fine outcome.
- Do not touch tests. Do not change behaviour or public APIs.
- `make check` must pass when you finish.
- Do not commit. The pipeline commits.
