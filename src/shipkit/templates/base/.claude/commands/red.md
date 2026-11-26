---
description: RED phase. Write failing tests for one slice, nothing else
argument-hint: <slice json or name>
---
Slice:

$ARGUMENTS

This is the RED phase of TDD. Write the tests for this slice. They must fail now, because the behaviour does not exist yet.

Rules:
- Write test files only. Do not write, stub or change implementation code. A test that cannot compile or import yet is an acceptable failure.
- Turn each test case in the slice into a real test. Add more only if the spec clearly demands them.
- Test behaviour through the public surface: HTTP endpoints for the backend, rendered UI and user interaction for the frontend. Do not test private internals.
- Each test asserts something specific. No `assert True`, no snapshot-only tests, no mocking the thing under test.
- Put tests where CLAUDE.md says tests live and follow the naming conventions there.
- Read the existing tests first and match their style.
- Run `make test` to confirm the new tests fail. If they pass, they test nothing: fix them.
- Do not commit. The pipeline commits.

Finish with a three-line summary: what you covered, what you deliberately left out, any assumption.
