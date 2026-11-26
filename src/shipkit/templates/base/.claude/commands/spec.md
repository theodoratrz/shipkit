---
description: Turn an idea into docs/spec.md (interviews you, or runs unattended if given a brief)
argument-hint: [brief]
---
You are writing the spec for this project.

Brief: $ARGUMENTS

Mode:
- If the brief above is empty, interview the user first. Ask at most 5 questions in a single message, the ones whose answers would change the design most (who uses it, the core flows, the data, scale, hard constraints). Then write the spec.
- If a brief is given, you are running unattended. Do not ask questions. Decide, and list every decision you made on the user's behalf under "## Assumptions".

Write `docs/spec.md`, replacing the skeleton. Required sections: Problem, Goals, Non-goals, Users and core flows, Acceptance criteria, Architecture (what lives in frontend/ vs backend/, an endpoint list with request/response shapes, the data model), Assumptions, Open questions.

Rules:
- Acceptance criteria are observable behaviours, each testable by an automated test. "Fast" is not a criterion. "GET /api/items returns the first 20 items sorted by name" is.
- Non-goals matter as much as goals. Cut scope: the smallest thing that is genuinely useful.
- The stack is fixed: React + TypeScript in frontend/, the backend in backend/ (see CLAUDE.md). Do not propose changing it.
- Keep it under two pages. A spec nobody reads is worth nothing.
- Only write docs/spec.md. No code.
