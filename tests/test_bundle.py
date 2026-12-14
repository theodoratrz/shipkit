"""What an outside reviewer is sent: built from real git history."""

from __future__ import annotations

from pathlib import Path

import pytest

from shipkit import gitutil as g
from shipkit.bundle import build_bundle
from shipkit.config import ReviewConfig

SLICE = '{"id": "01-greet", "name": "Greet"}'


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "r"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "spec.md").write_text("# Spec\nGreet people by name.\n")
    (root / "app.py").write_text("def health():\n    return 'ok'\n")
    (root / "README.md").write_text("readme\n")
    g.sh(["git", "init", "-q", "-b", "main"], root)
    g.commit_all(root, "init")
    return root, g.head(root)


def commit(root: Path, files: dict[str, str | bytes]) -> None:
    for name, content in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content)
    g.commit_all(root, "slice")


def build(root, base, **limits):
    return build_bundle(root, base, SLICE, ReviewConfig(**limits))


def test_bundle_has_spec_slice_diff_full_files_and_file_list(repo):
    root, base = repo
    commit(root, {"app.py": "def health():\n    return 'ok'\n\n\ndef greet(n):\n    return f'Hello, {n}!'\n",
                  "tests/test_greet.py": "def test_greet(): ...\n"})  # fmt: skip
    b = build(root, base)
    assert "Greet people by name." in b.text
    assert '"01-greet"' in b.text
    assert "+def greet(n):" in b.text  # the diff
    assert "return 'ok'" in b.text  # full text of the changed file, unchanged lines included
    assert "tests/test_greet.py" in b.text
    assert "README.md" in b.text  # in the file list, though unchanged
    assert b.cut == []


@pytest.mark.parametrize(
    "path",
    [".env", ".env.production", "config/.env.example", "deploy/server.pem", "certs/tls.key",
     "id_rsa", ".npmrc", "gcp-service-account.json", "credentials.json", "app/secrets.py"],
)  # fmt: skip
def test_secret_looking_files_are_never_sent(repo, path):
    root, base = repo
    commit(root, {path: "API_KEY=hunter2-very-secret\n", "app.py": "x = 1\n"})
    b = build(root, base)
    assert "hunter2" not in b.text
    assert any(path in c and "secret" in c for c in b.cut)  # so the review counts as partial


def test_a_deleted_secret_file_is_not_sent_either(repo):
    root, base = repo
    commit(root, {".env": "TOKEN=hunter2\n"})
    base2 = g.head(root)
    (root / ".env").unlink()
    g.commit_all(root, "remove env")
    assert "hunter2" not in build(root, base2).text


def test_binaries_are_never_sent(repo):
    root, base = repo
    commit(root, {"logo.png": b"\x89PNG\r\n\x1a\n\x00\x00binary\x00data", "app.py": "x = 1\n"})
    b = build(root, base)
    assert "PNG" not in b.text
    assert any("logo.png" in c and "binary" in c for c in b.cut)


def test_lockfiles_are_listed_but_not_sent_and_do_not_make_the_review_partial(repo):
    root, base = repo
    commit(root, {"frontend/package-lock.json": '{"lockfileVersion": 3, "marker": "LOCKDATA"}\n', "app.py": "x = 1\n"})
    b = build(root, base)
    assert "LOCKDATA" not in b.text
    assert "frontend/package-lock.json" in b.text
    assert b.cut == []


def test_a_large_file_is_reviewed_from_its_diff_and_marked_cut(repo):
    root, base = repo
    big = "".join(f"line_{i} = {i}\n" for i in range(5000))
    commit(root, {"big.py": big})
    b = build(root, base, max_file_bytes=1000)
    assert "line_4999" in b.text  # the diff still shows it
    assert b.text.count("line_4999") == 1  # but the full text was not added again
    assert any("big.py" in c for c in b.cut)


def test_the_diff_is_capped_and_marked_cut(repo):
    root, base = repo
    commit(root, {f"m{i}.py": "".join(f"v{i}_{j} = {j}\n" for j in range(200)) for i in range(5)})
    b = build(root, base, max_diff_bytes=3000)
    diff_part = b.text.split("<diff>")[1].split("</diff>")[0]
    assert len(diff_part.encode()) <= 3000 + 500  # cap plus the cut notices
    assert any("diff" in c for c in b.cut)


def test_the_whole_request_is_capped_and_marked_cut(repo):
    root, base = repo
    commit(root, {f"m{i}.py": "".join(f"v{i}_{j} = {j}\n" for j in range(300)) for i in range(5)})
    b = build(root, base, max_request_bytes=6000)
    assert len(b.text.encode()) <= 6000
    assert b.cut


def test_the_spec_is_cut_last_resort_and_marked(repo):
    root, base = repo
    (root / "docs" / "spec.md").write_text("# Spec\n" + "requirement. " * 2000)
    g.commit_all(root, "big spec")
    base = g.head(root)
    commit(root, {"app.py": "x = 2\n"})
    b = build(root, base, max_request_bytes=8000)
    assert len(b.text.encode()) <= 8000
    assert any("spec" in c for c in b.cut)
    assert "x = 2" in b.text  # the change itself still got in
