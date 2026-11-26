# Backend (FastAPI)

- Code in `app/`, routes under `/api`. Validate input with Pydantic models.
- Tests in `tests/test_*.py`. Test through HTTP with `fastapi.testclient.TestClient`, not by calling internals.
- `make check` = ruff format check, ruff lint, mypy (strict), pytest. If formatting fails, run `make fmt`.
- `make dev` serves on http://localhost:8000.
- Config via environment variables; no secrets in code.
