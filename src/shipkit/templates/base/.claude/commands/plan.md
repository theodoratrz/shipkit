---
description: Break docs/spec.md into vertical slices in docs/plan.json
argument-hint: [notes]
---
Read `docs/spec.md` and the existing code. Break the work into vertical slices and write them to `docs/plan.json`.

A slice is one user-visible behaviour, built through every layer it touches (API and UI as needed), and useful on its own.

Rules:
- 3 to 8 slices. Fewer is better.
- The first slice is the thinnest end-to-end path through the whole system: the frontend calls the backend and shows the result. Everything after builds on a working system.
- Each slice must fit in one focused session: a handful of files.
- Every acceptance criterion in the spec is covered by some slice. Do not invent features beyond the spec.
- Output only `docs/plan.json`: a JSON array of objects shaped exactly like this:
  `{"id": "01-short-kebab-name", "name": "Human readable name", "behaviour": "One or two sentences.", "tests": ["plain-English test case with input and expected result", "..."]}`
- `tests`: 3 to 8 concrete cases per slice, always including at least one failure or edge case (empty input, not found, invalid data).
- `id` is lowercase kebab-case, unique, prefixed with its order number.

$ARGUMENTS
