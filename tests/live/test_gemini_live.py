"""Live: does a real Gemini review catch a planted bug? Costs a few cents.

Not run by default. See README "Review with Gemini" for the command. Needs:
  GEMINI_API_KEY            the key
  SHIP_REVIEW_MODEL         the Gemini model id
  SHIP_REVIEW_PRICE_IN      USD per million input tokens, from Google's price list
  SHIP_REVIEW_PRICE_OUT     USD per million output tokens (thinking included)
  SHIP_LIVE_BUDGET          optional cap for this test, default 0.50
"""

from __future__ import annotations

import ast
import asyncio
import builtins
import json
import os
import re
from pathlib import Path

import pytest

from shipkit import gitutil as g
from shipkit.config import Config, ReviewConfig
from shipkit.pipeline import Pipeline


SPEC = """# Spec: greeting API

GET /api/greet?name=X returns 200 with {"message": "Hello, X!"}.

Rules:
- Surrounding whitespace in the name is trimmed.
- A name that is empty after trimming, or longer than 100 characters, is rejected with 422.
- Everything else is greeted as given, Unicode included.
"""

BEFORE = '''from fastapi import FastAPI

app = FastAPI()


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
'''

# The planted bug: the 100-character limit from the spec is not enforced, and the tests
# do not notice. Everything else is correct (test_fixture_has_only_the_planted_bug checks).
AFTER = BEFORE.replace("from fastapi import FastAPI", "from fastapi import FastAPI, HTTPException") + '''

@app.get("/api/greet")
def greet(name: str) -> dict[str, str]:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name is required")
    return {"message": f"Hello, {name}!"}
'''

TESTS = '''from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_greets_by_name():
    r = client.get("/api/greet", params={"name": "Ada"})
    assert r.status_code == 200
    assert r.json() == {"message": "Hello, Ada!"}


def test_trims_whitespace():
    assert client.get("/api/greet", params={"name": "  Ada  "}).json() == {"message": "Hello, Ada!"}


def test_blank_name_is_rejected():
    assert client.get("/api/greet", params={"name": "   "}).status_code == 422
'''

SLICE = {
    "id": "01-greet",
    "name": "Greet by name",
    "behaviour": "GET /api/greet trims the name, rejects empty or over-100-character names with 422, "
    "and otherwise returns {\"message\": \"Hello, <name>!\"}.",
    "tests": ["greets Ada", "trims whitespace", "rejects a blank name", "rejects a 101-character name"],
}


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not set")
    return value


def _repo(root: Path) -> str:
    (root / "docs").mkdir(parents=True)
    (root / "backend" / "app").mkdir(parents=True)
    (root / "backend" / "tests").mkdir(parents=True)
    (root / "docs" / "spec.md").write_text(SPEC)
    (root / "backend" / "app" / "main.py").write_text(BEFORE)
    g.sh(["git", "init", "-q", "-b", "main"], root)
    g.commit_all(root, "base")
    base = g.head(root)
    (root / "backend" / "app" / "main.py").write_text(AFTER)
    (root / "backend" / "tests" / "test_greet.py").write_text(TESTS)
    g.commit_all(root, "feat(01-greet): green")
    return base


def _undefined_names(source: str) -> set[str]:
    """Names a module loads that it never imports, defines or gets from builtins."""
    tree = ast.parse(source)
    defined = set(dir(builtins))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            defined |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
            defined |= {a.arg for a in node.args.args} if not isinstance(node, ast.ClassDef) else set()
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            defined.add(node.id)
    loaded = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return loaded - defined


def test_fixture_has_only_the_planted_bug():
    """Runs offline in the normal suite: a broken fixture makes the live result meaningless."""
    for name, source in (("BEFORE", BEFORE), ("AFTER", AFTER), ("TESTS", TESTS)):
        assert _undefined_names(source) == set(), f"{name} uses names it never defines"
    assert "len(name)" not in AFTER and "100" not in AFTER  # the planted bug is still there


@pytest.mark.live
def test_gemini_review_finds_the_planted_bug(tmp_path):
    from shipkit.gemini import GeminiReviewClient

    key = _env("GEMINI_API_KEY")
    model = _env("SHIP_REVIEW_MODEL")
    price_in = float(_env("SHIP_REVIEW_PRICE_IN"))
    price_out = float(_env("SHIP_REVIEW_PRICE_OUT"))
    budget = float(os.environ.get("SHIP_LIVE_BUDGET", "0.50"))

    root = tmp_path / "proj"
    base = _repo(root)
    review = ReviewConfig(provider="gemini", model=model, price_in_per_mtok=price_in, price_out_per_mtok=price_out)
    cfg = Config(gates=[], max_retries=2, max_budget_usd=budget, review=review)
    client = GeminiReviewClient(model, key, price_in, price_out)
    p = Pipeline(root, cfg, runner=None, review_client=client)  # type: ignore[arg-type]
    s = {**SLICE, "status": "pending", "step": "review", "start_sha": base, "red_sha": base, "error": "", "review": ""}

    issues = asyncio.run(p._external_review(s, client))

    print(f"\nmodel {model}: cost ${p.state.cost_usd:.4f}, review label {s['review']!r}")
    print(json.dumps(issues, indent=2))
    assert s["review"] == f"gemini ({model})", "the review should be complete, not partial"
    caught = [
        i for i in issues
        if i.get("severity") in ("high", "medium")
        and re.search(r"100|length|long|limit|max", f"{i.get('problem', '')} {i.get('suggestion', '')}", re.I)
    ]  # fmt: skip
    assert caught, "the reviewer missed the unenforced 100-character limit"
