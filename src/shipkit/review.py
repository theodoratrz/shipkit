"""Review results: one validator for every reviewer, whoever wrote the JSON."""

from __future__ import annotations

import json

SEVERITIES = ("high", "medium", "low")
BLOCKING = ("high", "medium")

# Same shape as the example in review.md. Used as the structured-output schema for reviewers
# that answer in one call.
REVIEW_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fix"]},
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": list(SEVERITIES)},
                    "file": {"type": "string"},
                    "problem": {"type": "string"},
                    "suggestion": {"type": "string"},
                },
                "required": ["severity", "problem"],
            },
        },
    },
    "required": ["verdict", "issues"],
}


def parse_review(text: str) -> tuple[list[dict] | None, str | None]:
    """Return (issues, None) or (None, what is wrong, written for the reviewer)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return None, f"not valid JSON ({e})"
    if not isinstance(data, dict):
        return None, "the top level must be an object with 'verdict' and 'issues'"
    if data.get("verdict") not in ("pass", "fix"):
        return None, "'verdict' must be \"pass\" or \"fix\""
    issues = data.get("issues")
    if not isinstance(issues, list):
        return None, "'issues' must be a list (empty when there is nothing to fix)"
    for n, issue in enumerate(issues, 1):
        if not isinstance(issue, dict):
            return None, f"issue {n} is not an object"
        if str(issue.get("severity", "")).lower() not in SEVERITIES:
            return None, f"issue {n}: 'severity' must be one of {', '.join(SEVERITIES)}"
        if not isinstance(issue.get("problem"), str) or not issue["problem"].strip():
            return None, f"issue {n}: 'problem' must say what is wrong"
    return issues, None


def blocking(issues: list[dict]) -> list[dict]:
    return [i for i in issues if str(i.get("severity", "")).lower() in BLOCKING]
