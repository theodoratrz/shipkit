"""Small subprocess and git helpers. The pipeline owns all commits; agents never commit."""

from __future__ import annotations

import subprocess
from pathlib import Path


def sh(cmd: str | list[str], cwd: Path | str, timeout: int = 1800) -> tuple[int, str]:
    """Run a command, return (exit_code, combined_output). Exit 124 on timeout."""
    try:
        p = subprocess.run(
            cmd,
            cwd=cwd,
            shell=isinstance(cmd, str),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        return 124, f"{out}\n[timed out after {timeout}s]"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def git(cwd: Path | str, *args: str) -> tuple[int, str]:
    return sh(["git", "-c", "core.quotepath=off", *args], cwd)


def is_repo(cwd: Path) -> bool:
    code, out = git(cwd, "rev-parse", "--is-inside-work-tree")
    return code == 0 and out.strip() == "true"


def head(cwd: Path) -> str:
    code, out = git(cwd, "rev-parse", "HEAD")
    if code != 0:
        raise RuntimeError("repository has no commits yet")
    return out.strip()


def current_branch(cwd: Path) -> str:
    return git(cwd, "rev-parse", "--abbrev-ref", "HEAD")[1].strip()


def branch_exists(cwd: Path, name: str) -> bool:
    return git(cwd, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}")[0] == 0


def create_branch(cwd: Path, name: str) -> None:
    code, out = git(cwd, "checkout", "-b", name)
    if code != 0:
        raise RuntimeError(f"could not create branch {name}: {out}")


def checkout(cwd: Path, name: str) -> None:
    code, out = git(cwd, "checkout", name)
    if code != 0:
        raise RuntimeError(f"could not check out {name}: {out}")


def is_dirty(cwd: Path) -> bool:
    return bool(git(cwd, "status", "--porcelain")[1].strip())


def exclude_locally(cwd: Path, pattern: str) -> None:
    """Add a pattern to .git/info/exclude so pipeline state never lands in a commit."""
    _, out = git(cwd, "rev-parse", "--git-path", "info/exclude")
    path = Path(cwd) / out.strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text() if path.exists() else ""
    if pattern not in existing.splitlines():
        path.write_text(existing + ("" if existing.endswith("\n") or not existing else "\n") + pattern + "\n")


def _identity(cwd: Path) -> list[str]:
    code, out = git(cwd, "config", "user.email")
    if code == 0 and out.strip():
        return []
    return ["-c", "user.name=shipkit", "-c", "user.email=shipkit@localhost"]


def commit_all(cwd: Path, message: str) -> str | None:
    """Stage everything and commit. Returns the new sha, or None if there was nothing to commit."""
    git(cwd, "add", "-A")
    if git(cwd, "diff", "--cached", "--quiet")[0] == 0:
        return None
    code, out = git(cwd, *_identity(cwd), "-c", "commit.gpgsign=false", "commit", "-q", "-m", message)
    if code != 0:
        raise RuntimeError(f"git commit failed: {out}")
    return head(cwd)


def changed_since(cwd: Path, sha: str) -> list[str]:
    """Files that differ from `sha` in the working tree, including untracked (non-ignored) files."""
    _, tracked = git(cwd, "diff", "--name-only", sha)
    _, untracked = git(cwd, "ls-files", "--others", "--exclude-standard")
    names = {n for n in (tracked + "\n" + untracked).splitlines() if n}
    return sorted(n for n in names if not n.startswith(".ship/"))


def exists_in(cwd: Path, sha: str, path: str) -> bool:
    return git(cwd, "cat-file", "-e", f"{sha}:{path}")[0] == 0


def restore_files(cwd: Path, sha: str, paths: list[str]) -> None:
    for p in paths:
        git(cwd, "checkout", sha, "--", p)


def revert_paths(cwd: Path, sha: str, paths: list[str]) -> None:
    """Put each path back to how it was at `sha`: restore it, or delete it if it did not exist."""
    for p in paths:
        if exists_in(cwd, sha, p):
            git(cwd, "checkout", sha, "--", p)
        else:
            (Path(cwd) / p).unlink(missing_ok=True)


def hard_reset(cwd: Path, sha: str) -> None:
    git(cwd, "reset", "--hard", "-q", sha)
    git(cwd, "clean", "-fdq")
