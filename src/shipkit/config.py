"""Project configuration, read from ship.toml in the project root."""

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

# Patterns are matched with fnmatch against repo-relative posix paths.
# Note: fnmatch's `*` also matches `/`, so "tests/*" covers tests/a/b.py.
TEST_GLOBS = [
    "tests/*",
    "*/tests/*",
    "test_*.py",
    "*/test_*.py",
    "*_test.py",
    "*.test.ts",
    "*.test.tsx",
    "*.spec.ts",
    "*.spec.tsx",
    "__tests__/*",
    "*/__tests__/*",
    "src/test/*",
    "*/src/test/*",
    "*Test.java",
    "*Tests.java",
    "*/testing/*",
    "*/fixtures/*",
]

# Non-test files the RED phase may still touch (a test can need a new dev dependency).
RED_ALLOWED_GLOBS = [
    "package.json",
    "*/package.json",
    "package-lock.json",
    "*/package-lock.json",
    "pyproject.toml",
    "*/pyproject.toml",
    "pom.xml",
    "*/pom.xml",
]

# Files that define *how* work is verified. An agent that edits these could fake a green
# check (e.g. `check:` -> `true`), so the pipeline reverts any agent change to them.
# Humans can still edit them, at a gate or between runs.
PROTECTED_GLOBS = [
    "Makefile",
    "*/Makefile",
    "ship.toml",
    "CLAUDE.md",
    ".claude/*",
    ".github/*",
    "scripts/*",
    "SECURITY.md",
    ".gitignore",
]

ALLOWED_TOOLS = [
    "Read",
    "Write",
    "Edit",
    "Glob",
    "Grep",
    "Bash(make:*)",
    "Bash(npm:*)",
    "Bash(npx:*)",
    "Bash(node:*)",
    "Bash(mvn:*)",
    "Bash(python:*)",
    "Bash(python3:*)",
    "Bash(pip:*)",
    "Bash(.venv/bin/python:*)",
    "Bash(.venv/bin/pip:*)",
    "Bash(.venv/bin/pytest:*)",
    "Bash(.venv/bin/ruff:*)",
    "Bash(.venv/bin/mypy:*)",
    "Bash(ls:*)",
    "Bash(cat:*)",
    "Bash(mkdir:*)",
    "Bash(git status:*)",
    "Bash(git diff:*)",
    "Bash(git log:*)",
    "Bash(git show:*)",
]

DENIED_TOOLS = [
    "Bash(git commit:*)",
    "Bash(git push:*)",
    "Bash(git reset:*)",
    "Bash(git checkout:*)",
    "Bash(git clean:*)",
    "Bash(git stash:*)",
    "Bash(rm -rf:*)",
    "Bash(sudo:*)",
]

REVIEW_TOOLS = [
    "Read",
    "Write",  # only to write .ship/review.json; the pipeline reverts anything else
    "Glob",
    "Grep",
    "Bash(git diff:*)",
    "Bash(git log:*)",
    "Bash(git show:*)",
    "Bash(git status:*)",
    "Bash(ls:*)",
    "Bash(cat:*)",
]


def matches(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


@dataclass
class Config:
    setup_command: str = ""
    check_command: str = "make check"
    test_command: str = "make test"
    test_globs: list[str] = field(default_factory=lambda: list(TEST_GLOBS))
    red_allowed_globs: list[str] = field(default_factory=lambda: list(RED_ALLOWED_GLOBS))
    protected_globs: list[str] = field(default_factory=lambda: list(PROTECTED_GLOBS))
    allowed_tools: list[str] = field(default_factory=lambda: list(ALLOWED_TOOLS))
    denied_tools: list[str] = field(default_factory=lambda: list(DENIED_TOOLS))
    gates: list[str] = field(default_factory=lambda: ["spec", "plan", "red"])
    max_retries: int = 3
    max_turns: int = 40
    max_slices: int = 8
    review_rounds: int = 2
    max_budget_usd: float = 20.0
    model: str | None = None
    review_model: str | None = None

    def is_test_file(self, path: str) -> bool:
        return matches(path, self.test_globs)

    def is_protected(self, path: str) -> bool:
        return matches(path, self.protected_globs)

    def red_may_touch(self, path: str) -> bool:
        return self.is_test_file(path) or matches(path, self.red_allowed_globs)


def load_config(project_dir: Path) -> Config:
    cfg = Config()
    path = Path(project_dir) / "ship.toml"
    if path.exists():
        data = tomllib.loads(path.read_text()).get("ship", {})
        known = {f.name for f in fields(Config)}
        for key, value in data.items():
            if key in known:
                setattr(cfg, key, value)
    return cfg
