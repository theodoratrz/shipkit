---
description: Fix blocking review findings for one slice
argument-hint: <slice json + issues>
---
A reviewer found blocking issues in this slice. Fix them.

Input:

$ARGUMENTS

Rules:
- Fix each issue properly. If an issue says a case is untested, write the test first in a new test file, watch it fail, then fix the code.
- Do not modify or delete committed tests. The pipeline restores them before verifying.
- If you believe an issue is wrong, do not argue by editing around it. Say why in your final message and leave that code alone.
- Do not widen scope. `make check` must pass when you finish.
- Do not commit. The pipeline commits.
