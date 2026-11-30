"""Shared fixtures: a tiny real git project and a scriptable fake agent.

The fake agent stands in for Claude. It edits files the way a good (or deliberately bad)
agent would, so the tests exercise the pipeline's verification logic for real:
real git, real `make`, real pytest inside the sample project.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

from shipkit import gitutil as g
from shipkit.runner import AgentRequest, AgentResult

SLICES = [
    {"id": "01-add", "name": "Add", "behaviour": "adds two numbers", "tests": ["add(1, 2) == 3"]},
    {"id": "02-sub", "name": "Sub", "behaviour": "subtracts", "tests": ["sub(3, 1) == 2"]},
]
CASES = {"add": ("(1, 2)", "3", "+"), "sub": ("(3, 1)", "2", "-")}


def slice_id(req: AgentRequest) -> str:
    m = re.search(r'"id": "([^"]+)"', req.prompt)
    assert m, "prompt carries no slice id"
    return m.group(1)


def fn_name(req: AgentRequest) -> str:
    return slice_id(req).split("-")[1]


def slice_test_path(root: Path, sid: str) -> Path:
    return root / "tests" / f"test_{sid.replace('-', '_')}.py"


# --- default (good) agent behaviours: (runner, req) -> None -------------------------------


def spec(r, req):
    (req.cwd / "docs" / "spec.md").write_text("# Spec\n" + "word " * 200)


def plan(r, req):
    (req.cwd / "docs" / "plan.json").write_text(json.dumps(SLICES))


def red(r, req):
    fn = fn_name(req)
    args, expected, _ = CASES[fn]
    slice_test_path(req.cwd, slice_id(req)).write_text(
        f"from calc import {fn}\n\n\ndef test_{fn}():\n    assert {fn}{args} == {expected}\n"
    )


def green(r, req):
    fn = fn_name(req)
    op = CASES[fn][2]
    with open(req.cwd / "calc.py", "a") as f:
        f.write(f"def {fn}(a, b):\n    return a {op} b\n")


def noop(r, req):
    pass


def review_pass(r, req):
    (req.cwd / ".ship").mkdir(exist_ok=True)
    (req.cwd / ".ship" / "review.json").write_text(json.dumps({"verdict": "pass", "issues": []}))


DEFAULTS = {
    "spec": spec,
    "plan": plan,
    "red": red,
    "green": green,
    "refactor": noop,
    "review": review_pass,
    "fix": noop,
}


class FakeRunner:
    def __init__(self, overrides=None, cost: float = 1.0):
        self.overrides = overrides or {}
        self.cost = cost
        self.calls: list[AgentRequest] = []
        self.count: Counter[str] = Counter()

    async def run(self, req: AgentRequest) -> AgentResult:
        self.calls.append(req)
        self.count[req.role] += 1
        self.overrides.get(req.role, DEFAULTS[req.role])(self, req)
        return AgentResult(text="ok", cost_usd=self.cost, turns=1)

    @property
    def roles(self) -> list[str]:
        return [c.role for c in self.calls]


@pytest.fixture(autouse=True)
def _no_bytecode(monkeypatch):
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "docs").mkdir()
    # Use the interpreter running these tests, so the sample project sees the same pytest.
    py = sys.executable
    (root / "Makefile").write_text(
        f"check:\n\t{py} -m pytest -q -p no:cacheprovider tests\n\n"
        f"test:\n\t{py} -m pytest -q -p no:cacheprovider tests\n"
    )
    (root / "tests" / "test_smoke.py").write_text("def test_smoke():\n    assert True\n")
    (root / "docs" / "spec.md").write_text("<!-- SKELETON: replace -->\n# spec\n")
    (root / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    g.sh(["git", "init", "-q", "-b", "main"], root)
    g.commit_all(root, "init")
    return root


def git_subjects(root: Path) -> list[str]:
    return g.git(root, "log", "--format=%s")[1].splitlines()
