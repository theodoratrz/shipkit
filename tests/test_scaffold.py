from __future__ import annotations

import pytest

from shipkit import gitutil as g
from shipkit.commands import load_command
from shipkit.config import Config, load_config
from shipkit.scaffold import scaffold, slugify

PROMPTS = ["spec", "plan", "red", "green", "refactor", "review", "fix"]


@pytest.mark.parametrize("backend,marker", [("python", "backend/pyproject.toml"), ("java", "backend/pom.xml")])
def test_scaffold_creates_a_committed_project(tmp_path, backend, marker):
    dest = scaffold("My Cool App!", backend, tmp_path / "my-cool-app")

    for path in ("frontend/package.json", "frontend/src/App.test.tsx", marker, "Makefile",
                 "CLAUDE.md", "ship.toml", ".gitignore", "docs/spec.md", ".env.example", "SECURITY.md",
                 ".github/workflows/ci.yml", ".github/workflows/backend.yml", ".github/workflows/security.yml",
                 ".github/workflows/codeql.yml", ".github/dependabot.yml", "scripts/github-setup.sh",
                 "docker-compose.yml", "frontend/Dockerfile", "frontend/nginx.conf.template",
                 "backend/Dockerfile", "backend/.dockerignore"):  # fmt: skip
        assert (dest / path).exists(), path
    assert not (dest / "backend" / "_root").exists()
    assert (dest / "scripts" / "github-setup.sh").stat().st_mode & 0o111
    for name in PROMPTS:
        assert (dest / ".claude" / "commands" / f"{name}.md").exists()

    assert not (dest / "_gitignore").exists()
    assert "my-cool-app" in (dest / "frontend" / "package.json").read_text()
    placeholders = ("{{name}}", "{{codeql_language}}", "{{dependabot_ecosystem}}")
    leftovers = [p for p in dest.rglob("*") if p.is_file() and "/.git/" not in p.as_posix()
                 and any(ph in p.read_text() for ph in placeholders)]  # fmt: skip
    assert leftovers == []
    ci = (dest / ".github" / "workflows" / "ci.yml").read_text()
    assert "${{ github.sha }}" in ci  # GitHub expressions untouched by substitution
    expected = {"python": ("python", "pip"), "java": ("java-kotlin", "maven")}[backend]
    assert expected[0] in (dest / ".github" / "workflows" / "codeql.yml").read_text()
    assert f"package-ecosystem: {expected[1]}" in (dest / ".github" / "dependabot.yml").read_text()

    assert g.git(dest, "log", "--oneline")[1].count("\n") == 1  # exactly one commit
    assert not g.is_dirty(dest)
    assert g.git(dest, "check-ignore", ".ship/state.json")[0] == 0


def test_workflow_actions_are_pinned_to_shas(tmp_path):
    import re

    dest = scaffold("pins", "python", tmp_path / "pins")
    uses = []
    for wf in (dest / ".github" / "workflows").glob("*.yml"):
        uses += re.findall(r"uses:\s*(\S+)", wf.read_text())
    third_party = [u for u in uses if not u.startswith("./")]
    assert third_party
    assert all(re.search(r"@[0-9a-f]{40}$", u) for u in third_party), third_party


def test_protected_files_cover_verification_config():
    cfg = Config()
    for path in ("Makefile", "backend/Makefile", ".github/workflows/ci.yml", "CLAUDE.md",
                 ".claude/commands/red.md", "ship.toml", "scripts/github-setup.sh"):  # fmt: skip
        assert cfg.is_protected(path), path
    for path in ("backend/app/main.py", "backend/Dockerfile", "docker-compose.yml", "frontend/src/App.tsx"):
        assert not cfg.is_protected(path), path


def test_scaffold_rejects_bad_input(tmp_path):
    with pytest.raises(ValueError):
        scaffold("x", "ruby", tmp_path / "x")
    (tmp_path / "taken").mkdir()
    with pytest.raises(FileExistsError):
        scaffold("taken", "python", tmp_path / "taken")


def test_slugify():
    assert slugify("My Cool App!") == "my-cool-app"
    with pytest.raises(ValueError):
        slugify("!!!")


def test_scaffolded_ship_toml_loads(tmp_path):
    dest = scaffold("demo", "python", tmp_path / "demo")
    cfg = load_config(dest)
    assert cfg.check_command == "make check" and cfg.setup_command == "make setup"
    assert cfg.gates == ["spec", "plan", "red"]


def test_is_test_file_classification():
    cfg = Config()
    for path in ("tests/test_x.py", "backend/tests/test_x.py", "frontend/src/App.test.tsx",
                 "frontend/src/__tests__/a.ts", "backend/src/test/java/app/HealthControllerTest.java"):  # fmt: skip
        assert cfg.is_test_file(path), path
    for path in ("backend/app/main.py", "frontend/src/App.tsx", "calc.py", "docs/spec.md", "Makefile"):
        assert not cfg.is_test_file(path), path


def test_red_may_touch_dependency_manifests_but_not_source():
    cfg = Config()
    assert cfg.red_may_touch("frontend/package.json")
    assert cfg.red_may_touch("backend/pom.xml")
    assert not cfg.red_may_touch("frontend/src/App.tsx")


def test_prompt_loading(tmp_path):
    text = load_command(tmp_path, "red", '{"id": "01-x"}')  # falls back to the packaged copy
    assert '{"id": "01-x"}' in text
    assert "$ARGUMENTS" not in text and not text.startswith("---")

    custom = tmp_path / ".claude" / "commands"
    custom.mkdir(parents=True)
    (custom / "red.md").write_text("---\ndescription: mine\n---\nMy own prompt: $ARGUMENTS")
    assert load_command(tmp_path, "red", "slice") == "My own prompt: slice"

    with pytest.raises(FileNotFoundError):
        load_command(tmp_path, "nonexistent")


def test_every_prompt_takes_arguments_or_is_self_contained():
    for name in ("red", "green", "refactor", "review", "fix", "spec"):
        assert "$ARGUMENTS" in load_command.__globals__["PACKAGED"].joinpath(f"{name}.md").read_text()


def test_scaffolded_files_are_world_readable(tmp_path):
    """Docker images run as non-root and read these files; owner-only templates broke nginx."""
    dest = scaffold("perms", "python", tmp_path / "perms")
    for f in dest.rglob("*"):
        if f.is_file() and ".git" not in f.relative_to(dest).parts:
            assert f.stat().st_mode & 0o044 == 0o044, f
    assert (dest / "scripts" / "github-setup.sh").stat().st_mode & 0o111 == 0o111


def test_frontend_conf_d_tmpfs_is_writable_by_nginx(tmp_path):
    dest = scaffold("tmpfs", "python", tmp_path / "tmpfs")
    assert "/etc/nginx/conf.d:uid=101,gid=101" in (dest / "docker-compose.yml").read_text()
