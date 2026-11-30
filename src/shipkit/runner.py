"""The only module that talks to Claude. Everything else depends on the AgentRunner protocol,
so the pipeline can be tested with a fake agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

SYSTEM_APPEND = """\
You are one step in an automated TDD pipeline that runs unattended. Nobody can answer
questions: make reasonable decisions and state them in your final message. Do not run git
commit, push, reset or checkout; the pipeline commits for you. Follow the phase rules in the
prompt exactly. The pipeline verifies them with code and rejects any violation."""


@dataclass
class AgentRequest:
    role: str
    prompt: str
    cwd: Path
    max_turns: int
    max_budget_usd: float
    allowed_tools: list[str] = field(default_factory=list)
    disallowed_tools: list[str] = field(default_factory=list)
    model: str | None = None


@dataclass
class AgentResult:
    text: str = ""
    cost_usd: float = 0.0
    turns: int = 0
    is_error: bool = False
    denials: list[str] = field(default_factory=list)  # tool calls refused by the allow list


class AgentRunner(Protocol):
    async def run(self, req: AgentRequest) -> AgentResult: ...


class ClaudeRunner:
    """Runs one agent session through the Claude Agent SDK (the engine behind Claude Code).

    Auth: set ANTHROPIC_API_KEY, or be logged in to Claude Code on this machine.
    """

    def __init__(self, progress: Callable[[str], None] | None = None):
        self.progress = progress or (lambda _msg: None)

    async def run(self, req: AgentRequest) -> AgentResult:
        from claude_agent_sdk import (
            AssistantMessage,
            ClaudeAgentOptions,
            ResultMessage,
            ToolUseBlock,
            query,
        )

        options = ClaudeAgentOptions(
            cwd=str(req.cwd),
            system_prompt={"type": "preset", "preset": "claude_code", "append": SYSTEM_APPEND},
            setting_sources=["project"],  # loads CLAUDE.md
            # dontAsk refuses every tool call not on allowed_tools. acceptEdits would also
            # auto-approve file-changing shell commands (touch, rm, redirects) off the list.
            permission_mode="dontAsk",
            allowed_tools=req.allowed_tools,
            disallowed_tools=req.disallowed_tools,
            max_turns=req.max_turns,
            max_budget_usd=req.max_budget_usd,
            model=req.model,
        )
        result: ResultMessage | None = None
        crash: Exception | None = None
        try:
            async for msg in query(prompt=req.prompt, options=options):
                if isinstance(msg, AssistantMessage):
                    for block in msg.content:
                        if isinstance(block, ToolUseBlock):
                            self.progress(f"    · {_describe_tool(block.name, block.input, req.cwd)}")
                elif isinstance(msg, ResultMessage):
                    result = msg
        except Exception as e:  # noqa: BLE001
            # On max turns / max budget the SDK yields the error result and *then* raises.
            # Either way this is a failed attempt for the pipeline to handle, not a crash.
            crash = e
        if result is None:
            return AgentResult(text=f"agent crashed: {crash or 'no result'}", is_error=True)
        text = result.result or "; ".join(result.errors or [])
        if result.is_error and result.subtype not in text:
            text = f"{result.subtype}: {text}" if text else result.subtype
        return AgentResult(
            text=text,
            cost_usd=result.total_cost_usd or 0.0,
            turns=result.num_turns,
            is_error=result.is_error or crash is not None,
            denials=[_describe_tool(d.get("tool_name", "?"), d.get("tool_input") or {}, req.cwd)
                     for d in (result.permission_denials or [])],
        )


def _describe_tool(name: str, inp: dict, cwd: Path | None = None) -> str:
    """One short line: project-relative paths, first line of a command."""
    target = str(
        inp.get("file_path") or inp.get("command") or inp.get("pattern") or inp.get("url") or ""
    )
    if cwd is not None and target.startswith(str(cwd) + "/"):
        target = target[len(str(cwd)) + 1 :]
    first, _, rest = target.partition("\n")
    if len(first) > 70:
        first, rest = first[:70], "x"
    return f"{name} {first}{' …' if rest else ''}".strip()
