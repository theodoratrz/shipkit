"""ClaudeRunner against a scripted stand-in for claude_agent_sdk.query (no network).

The behaviours pinned here were observed against the real SDK (0.2.x) in a live run.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import claude_agent_sdk
import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, ToolUseBlock
from claude_agent_sdk._errors import ResultError

from shipkit.runner import AgentRequest, ClaudeRunner, _describe_tool


def result_message(**kw) -> ResultMessage:
    base = dict(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=3,
        session_id="s",
        total_cost_usd=0.25,
        result="done",
    )
    base.update(kw)
    return ResultMessage(**base)


def fake_query(messages, raise_after: Exception | None = None, seen: dict | None = None):
    async def query(*, prompt, options):
        if seen is not None:
            seen["options"] = options
        for m in messages:
            yield m
        if raise_after is not None:
            raise raise_after

    return query


def request(tmp_path: Path) -> AgentRequest:
    return AgentRequest(
        role="green",
        prompt="do it",
        cwd=tmp_path,
        max_turns=5,
        max_budget_usd=1.0,
        allowed_tools=["Read", "Bash(make:*)"],
        disallowed_tools=["Bash(git commit:*)"],
    )


def run(runner: ClaudeRunner, req: AgentRequest):
    return asyncio.run(runner.run(req))


def test_success_maps_result_fields(monkeypatch, tmp_path):
    monkeypatch.setattr(claude_agent_sdk, "query", fake_query([result_message()]))
    res = run(ClaudeRunner(), request(tmp_path))
    assert (res.text, res.cost_usd, res.turns, res.is_error) == ("done", 0.25, 3, False)


@pytest.mark.parametrize(
    "subtype,message",
    [
        ("error_max_turns", "Reached maximum number of turns (5)"),
        ("error_max_budget_usd", "Reached maximum budget ($0.08)"),
    ],
)
def test_sdk_raising_after_an_error_result_is_a_failed_attempt_not_a_crash(
    monkeypatch, tmp_path, subtype, message
):
    # Real SDK behaviour: it yields the error ResultMessage, then raises from query().
    final = result_message(subtype=subtype, is_error=True, result=None, total_cost_usd=0.4)
    monkeypatch.setattr(
        claude_agent_sdk, "query", fake_query([final], raise_after=ResultError(message))
    )
    res = run(ClaudeRunner(), request(tmp_path))
    assert res.is_error
    assert res.cost_usd == 0.4, "money already spent must still be counted"
    assert subtype in res.text


def test_sdk_crash_without_any_result_is_a_failed_attempt(monkeypatch, tmp_path):
    monkeypatch.setattr(claude_agent_sdk, "query", fake_query([], raise_after=RuntimeError("cli died")))
    res = run(ClaudeRunner(), request(tmp_path))
    assert res.is_error
    assert "cli died" in res.text


def test_allow_list_is_enforced_with_dont_ask(monkeypatch, tmp_path):
    # acceptEdits silently allows file-changing shell commands (touch, rm) that are not on the
    # allow list; dontAsk refuses everything not listed.
    seen: dict = {}
    monkeypatch.setattr(claude_agent_sdk, "query", fake_query([result_message()], seen=seen))
    run(ClaudeRunner(), request(tmp_path))
    opts = seen["options"]
    assert opts.permission_mode == "dontAsk"
    assert opts.allowed_tools == ["Read", "Bash(make:*)"]
    assert opts.disallowed_tools == ["Bash(git commit:*)"]


def test_permission_denials_are_reported(monkeypatch, tmp_path):
    denials = [
        {"tool_name": "Bash", "tool_use_id": "1", "tool_input": {"command": "curl --version"}},
        {"tool_name": "WebFetch", "tool_use_id": "2", "tool_input": {"url": "https://x.test"}},
    ]
    monkeypatch.setattr(
        claude_agent_sdk, "query", fake_query([result_message(permission_denials=denials)])
    )
    res = run(ClaudeRunner(), request(tmp_path))
    assert res.denials == ["Bash curl --version", "WebFetch https://x.test"]


def test_progress_lines_are_short_and_relative(monkeypatch, tmp_path):
    lines: list[str] = []
    tool_uses = [
        ToolUseBlock(id="1", name="Write", input={"file_path": str(tmp_path / "backend" / "app" / "main.py")}),
        ToolUseBlock(id="2", name="Bash", input={"command": "cat >> a.py <<'EOF'\nline\nEOF"}),
    ]
    monkeypatch.setattr(
        claude_agent_sdk,
        "query",
        fake_query([AssistantMessage(content=tool_uses, model="m"), result_message()]),
    )
    run(ClaudeRunner(progress=lines.append), request(tmp_path))
    assert lines == ["    · Write backend/app/main.py", "    · Bash cat >> a.py <<'EOF' …"]


def test_describe_tool_keeps_paths_outside_the_project_absolute(tmp_path):
    assert _describe_tool("Read", {"file_path": "/etc/hosts"}, tmp_path) == "Read /etc/hosts"
