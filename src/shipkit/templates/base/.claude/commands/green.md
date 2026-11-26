---
description: GREEN phase. Make the failing tests pass with the smallest sensible implementation
argument-hint: <slice json or name>
---
Slice:

$ARGUMENTS

This is the GREEN phase of TDD. Failing tests for this slice are already written and committed. Make them pass.

Rules:
- Run `make test` to see what fails, implement, and repeat until `make check` exits 0. `make check` is the definition of done.
- Do not modify or delete committed tests. The pipeline restores them to the committed version before verifying, so edits are wasted. If a test looks wrong, say so in your final message instead.
- You may add new tests for edge cases you discover, in new files.
- Smallest reasonable implementation. No features beyond this slice, no speculative abstractions, no new dependencies unless the slice needs one.
- If the API or behaviour changed, update the relevant section of docs/spec.md and the frontend/backend contract in the same slice. A frontend that calls an endpoint the backend does not serve is a bug.
- Do not commit. The pipeline commits.

Finish with a short summary: what you built and anything the next slice should know.
