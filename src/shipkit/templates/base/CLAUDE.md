# {{name}}

Read `docs/spec.md` for what we are building. This file is how we build it.

## Layout

- `frontend/`: React + TypeScript (Vite, Vitest, Testing Library, ESLint). Dev server on :5173, proxies `/api` to the backend.
- `backend/`: independent HTTP API on :8000. All routes live under `/api`.
- `docs/spec.md`: the contract. `docs/plan.json`: the slices. `docs/decisions/`: short notes on non-obvious choices.

## Commands (run from the repo root)

- `make setup`: install everything
- `make test`: run all tests
- `make check`: format, lint, types and tests. **This is the definition of done.** CI runs the same command.
- `make audit`: known-vulnerable dependencies (not part of `check`; CI runs it).
- `make up` / `make down`: the production-like Docker stack on http://localhost:8080.
- Dev servers: `make -C frontend dev` and `make -C backend dev` in two terminals.

## Docker

- `frontend/Dockerfile`: builds the app, serves it with unprivileged nginx on :8080, proxies `/api` to the backend.
- `backend/Dockerfile`: non-root, serves on :8000, health check on `/api/health`. Keep that endpoint.
- `docker-compose.yml` runs both read-only with all capabilities dropped. If the backend needs to write files, add a volume or tmpfs; do not remove the hardening.
- A new runtime dependency must work in the image too (CI builds and smoke-tests it on every PR).

## Do not edit

`Makefile`s, `.github/`, `CLAUDE.md`, `ship.toml`, `.claude/`, `scripts/`, `SECURITY.md`, `.gitignore`. They define how work is verified. When the pipeline runs you, it reverts any change to them. If one needs to change, say so in your final message.

## TDD rules

1. Work in vertical slices: one behaviour, through every layer it touches.
2. Red first. Write the failing test, watch it fail for the right reason, then write code.
3. Tests go where they live: `frontend/src/**/*.test.tsx`, backend per its own README. Test behaviour through the public surface (HTTP endpoints, rendered UI), not internals.
4. Never weaken a test to make it pass. If a test is wrong, say so instead of editing around it.
5. Smallest implementation that passes. No speculative abstractions.

## Conventions

- Frontend and backend only talk over HTTP/JSON. Keep the contract in `docs/spec.md` in sync with both sides.
- Frontend: function components, hooks, explicit types, no `any`. Handle loading and error states.
- Validate all input at the backend boundary. Never trust the client.
- No secrets in code: use environment variables and keep `.env.example` current. CI scans the whole git history for secrets, so a committed key is a failed build and a key to rotate.
- Security basics: parameterised queries only, validate and bound every input (size, type, range), never log secrets or tokens, no `dangerouslySetInnerHTML` with user data, keep CORS closed (the frontend reaches the API through the same origin).
- Add dependencies only when a slice needs them.
- Record a non-obvious decision in `docs/decisions/` (a few lines is enough).
- Do not commit or push unless asked. When the pipeline runs you, it commits for you.
