"""Project configuration, read from ship.toml in the project root."""

from __future__ import annotations

import fnmatch
import re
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


class ConfigError(ValueError):
    """ship.toml or the environment is not usable. Raised before any agent runs."""


REVIEW_PROVIDERS = ("claude", "gemini")
# The only place each provider's key is read from. ship.toml never holds secrets.
REVIEW_KEY_ENV = {"gemini": "GEMINI_API_KEY"}
_SECRET_KEY_RE = re.compile(r"key|token|secret|password|credential", re.IGNORECASE)
_SAFE_KEYS = {"max_output_tokens"}  # contains "token" but is not a secret


@dataclass
class ReviewConfig:
    """[ship.review]: who reviews each slice. Default: a Claude agent, as before."""

    provider: str = "claude"
    model: str | None = None
    price_in_per_mtok: float | None = None  # USD per million input tokens
    price_out_per_mtok: float | None = None  # USD per million output tokens, thinking included
    max_output_tokens: int = 16000  # thinking tokens count against this too
    max_file_bytes: int = 40_000  # one changed file's full text
    max_diff_bytes: int = 150_000  # the whole diff
    max_request_bytes: int = 400_000  # everything sent in one request


def _refuse_secrets(table: dict, where: str) -> None:
    for key in table:
        if key not in _SAFE_KEYS and _SECRET_KEY_RE.search(key):
            raise ConfigError(
                f"{where}.{key} looks like a secret. ship.toml is committed to git, so keys never go "
                "there: set them in the environment instead (e.g. GEMINI_API_KEY)."
            )


def validate_review(r: ReviewConfig) -> None:
    if r.provider not in REVIEW_PROVIDERS:
        raise ConfigError(f"[ship.review] provider must be one of {', '.join(REVIEW_PROVIDERS)}, not {r.provider!r}.")
    for name in ("max_output_tokens", "max_file_bytes", "max_diff_bytes", "max_request_bytes"):
        v = getattr(r, name)
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise ConfigError(f"[ship.review] {name} must be a whole number above 0.")
    for name in ("price_in_per_mtok", "price_out_per_mtok"):
        v = getattr(r, name)
        if v is None and r.provider == "claude":
            continue  # Claude reports its own cost
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            raise ConfigError(
                f"[ship.review] {name} must be a price above 0 (USD per million tokens). "
                "It is what keeps the budget cap working for this reviewer."
            )
    if r.provider != "claude" and not (isinstance(r.model, str) and r.model.strip()):
        raise ConfigError(f"[ship.review] model is required for provider {r.provider!r}.")


def review_api_key(r: ReviewConfig, env: dict[str, str]) -> str | None:
    """The reviewer's API key, from its one environment variable. Checked before any agent runs."""
    validate_review(r)
    var = REVIEW_KEY_ENV.get(r.provider)
    if var is None:
        return None
    key = (env.get(var) or "").strip()
    if not key:
        raise ConfigError(f"The {r.provider} reviewer needs {var} set in the environment.")
    return key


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
    review: ReviewConfig = field(default_factory=ReviewConfig)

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
        review = data.pop("review", None)
        _refuse_secrets(data, "[ship]")
        known = {f.name for f in fields(Config)} - {"review"}
        for key, value in data.items():
            if key in known:
                setattr(cfg, key, value)
        if review is not None:
            if not isinstance(review, dict):
                raise ConfigError("[ship.review] must be a table.")
            _refuse_secrets(review, "[ship.review]")
            known_r = {f.name for f in fields(ReviewConfig)}
            unknown = sorted(set(review) - known_r)
            if unknown:
                raise ConfigError(f"[ship.review] has unknown settings: {', '.join(unknown)}.")
            cfg.review = ReviewConfig(**review)
    validate_review(cfg.review)
    return cfg
