"""Load prompt templates from .claude/commands/*.md.

The same files are the slash commands you use interactively in Claude Code and the prompts
the pipeline sends, so there is one source of truth. If a project is missing one, fall back
to the copy shipped with shipkit.
"""

from __future__ import annotations

from pathlib import Path

PACKAGED = Path(__file__).parent / "templates" / "base" / ".claude" / "commands"


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[end + 5 :].lstrip("\n")
    return text


def load_command(project_dir: Path, name: str, args: str = "") -> str:
    path = Path(project_dir) / ".claude" / "commands" / f"{name}.md"
    if not path.exists():
        path = PACKAGED / f"{name}.md"
    if not path.exists():
        raise FileNotFoundError(f"no prompt template named {name!r}")
    return _strip_frontmatter(path.read_text()).replace("$ARGUMENTS", args)
