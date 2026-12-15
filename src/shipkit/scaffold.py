"""`ship new`: stamp out a project from the templates."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import gitutil as g

TEMPLATES = Path(__file__).parent / "templates"
SKIP_DIRS = {"node_modules", ".venv", "target", "__pycache__", "dist"}

# Per-backend values substituted into shared files (CodeQL languages, Dependabot ecosystems).
BACKENDS = {
    "python": {"codeql_language": "python", "dependabot_ecosystem": "pip"},
    "java": {"codeql_language": "java-kotlin", "dependabot_ecosystem": "maven"},
}


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise ValueError(f"cannot make a project name from {name!r}")
    return slug


def _copy(src: Path, dst: Path) -> None:
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if SKIP_DIRS & set(rel.parts):
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
            # Fixed modes, not the template's own: files copied into Docker images are read
            # by non-root users (nginx is uid 101), and a template checked out or installed
            # owner-only (0600) would otherwise break the image, though never in CI.
            target.chmod(0o755 if item.stat().st_mode & 0o100 else 0o644)


def _substitute(root: Path, values: dict[str, str]) -> None:
    # Only these exact keys are replaced, so GitHub's ${{ ... }} expressions are left alone.
    for f in root.rglob("*"):
        if not f.is_file() or ".git" in f.relative_to(root).parts[:1]:
            continue
        try:
            text = f.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        new = text
        for key, value in values.items():
            new = new.replace("{{" + key + "}}", value)
        if new != text:
            f.write_text(new)


def scaffold(name: str, backend: str, dest: Path) -> Path:
    """Create `dest` (must not exist) with base + frontend + chosen backend, and commit it."""
    if backend not in BACKENDS:
        raise ValueError(f"backend must be one of: {', '.join(BACKENDS)}")
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")
    slug = slugify(name)
    dest.mkdir(parents=True)
    _copy(TEMPLATES / "base", dest)
    _copy(TEMPLATES / "frontend", dest / "frontend")
    _copy(TEMPLATES / f"backend-{backend}", dest / "backend")

    # A backend can contribute files at the project root (its CI workflow) via backend/_root/.
    root_overlay = dest / "backend" / "_root"
    if root_overlay.exists():
        _copy(root_overlay, dest)
        shutil.rmtree(root_overlay)

    # Stored without the leading dot so packaging tools cannot drop it.
    (dest / "_gitignore").rename(dest / ".gitignore")
    (dest / "scripts" / "github-setup.sh").chmod(0o755)
    _substitute(dest, {"name": slug, **BACKENDS[backend]})

    g.sh(["git", "init", "-q", "-b", "main"], dest)
    if g.commit_all(dest, f"chore: scaffold {slug} (react-ts + {backend})") is None:
        raise RuntimeError("scaffold produced no files")
    return dest
