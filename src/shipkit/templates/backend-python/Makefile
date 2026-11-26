VENV := .venv
BIN := $(VENV)/bin

.PHONY: setup check test dev fmt audit

setup:
	python3 -m venv $(VENV)
	$(BIN)/pip install -q -e ".[dev]"

# Auto-fix formatting and import order. Run this if `make check` complains about style.
fmt:
	$(BIN)/ruff format .
	$(BIN)/ruff check --fix .

check:
	$(BIN)/ruff format --check .
	$(BIN)/ruff check .
	$(BIN)/mypy
	$(BIN)/pytest -q

test:
	$(BIN)/pytest -q

# Audits the installed environment (runtime and dev deps) against the PyPI advisory database.
audit:
	$(BIN)/pip-audit --skip-editable

dev:
	$(BIN)/uvicorn app.main:app --reload --port 8000
