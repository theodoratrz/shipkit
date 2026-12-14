"""What an outside reviewer is sent, built in code from git.

An outside reviewer gets no tools: one request carries the spec, the slice, its diff, the
full text of the changed files and a list of the project's files. Two rules hold whatever
the slice committed:

- Secret-looking files and binaries are never sent, not even their diff.
- Size is capped per file, for the diff and for the whole request. Anything left out is
  recorded in `cut`, and a review with anything in `cut` is reported as partial.
"""

from __future__ import annotations

import fnmatch
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .config import ReviewConfig

# Matched against the file name, lower-cased. Deliberately broad: a false positive only
# makes a review partial, a false negative sends a secret to another company.
SECRET_GLOBS = [
    ".env", ".env.*", "*.env",
    "*.pem", "*.key", "*.p8", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.ppk", "*.kdbx", "*.tfvars",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    ".npmrc", ".pypirc", ".netrc", ".git-credentials", ".htpasswd",
    "credentials*", "*credentials.json", "*service-account*", "*secret*",
]  # fmt: skip
LOCKFILES = {
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "uv.lock",
    "poetry.lock", "pipfile.lock", "cargo.lock", "gemfile.lock", "composer.lock", "go.sum",
}  # fmt: skip
NOTICE_RESERVE = 2000  # bytes kept back for the "not sent" list


def is_secret(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return any(fnmatch.fnmatchcase(name, g) for g in SECRET_GLOBS)


def is_lockfile(path: str) -> bool:
    return PurePosixPath(path).name.lower() in LOCKFILES


@dataclass
class Bundle:
    text: str
    cut: list[str] = field(default_factory=list)  # what was left out, and why


def _git(root: Path, *args: str) -> bytes:
    p = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args], cwd=root, capture_output=True, check=True
    )
    return p.stdout


def _blob(root: Path, rev: str, path: str) -> bytes | None:
    p = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=root, capture_output=True)
    return p.stdout if p.returncode == 0 else None


def _is_binary(data: bytes | None) -> bool:
    if data is None:
        return False
    if b"\x00" in data[:8000]:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _fit(text: str, limit: int) -> str:
    """Cut text to at most `limit` UTF-8 bytes, on a character boundary."""
    raw = text.encode()
    return text if len(raw) <= limit else raw[: max(limit, 0)].decode("utf-8", errors="ignore")


def _size(text: str) -> int:
    return len(text.encode())


def build_bundle(root: Path, base_sha: str, slice_json: str, limits: ReviewConfig, reserved: int = 0) -> Bundle:
    """Everything a tool-less reviewer needs for the slice base_sha..HEAD.

    `reserved` is the size of the prompt the bundle is appended to, so the whole request
    stays under limits.max_request_bytes.
    """
    root = Path(root)
    cut: list[str] = []
    not_sent: list[str] = []  # listed for the reviewer; lockfiles only, not a cut
    rng = f"{base_sha}..HEAD"

    entries = _git(root, "diff", "--name-status", "--no-renames", "-z", rng).decode().split("\0")
    changes = [(entries[i], entries[i + 1]) for i in range(0, len(entries) - 1, 2)]
    binary_by_numstat = {
        line.split("\t", 2)[2]
        for line in _git(root, "diff", "--numstat", "--no-renames", "-z", rng).decode().split("\0")
        if line.startswith("-\t-\t")
    }

    sendable: list[tuple[str, str]] = []
    for status, path in changes:
        if is_secret(path):
            cut.append(f"{path}: withheld, may contain secrets")
        elif is_lockfile(path):
            not_sent.append(f"{path}: lockfile, contents not sent")
        elif path in binary_by_numstat or _is_binary(_blob(root, "HEAD" if status != "D" else base_sha, path)):
            cut.append(f"{path}: binary, not sent")
        else:
            sendable.append((status, path))

    budget = limits.max_request_bytes - reserved - NOTICE_RESERVE
    head = f"<slice>\n{slice_json}\n</slice>\n\n"
    budget -= _size(head)

    # 1. The change itself comes first: it is what is under review.
    diff_parts: list[str] = []
    diff_budget = min(limits.max_diff_bytes, max(budget, 0))
    used = 0
    for status, path in sendable:
        d = _git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", rng, "--", path)
        piece = d.decode("utf-8", errors="replace")
        room = diff_budget - used
        if _size(piece) <= room:
            diff_parts.append(piece)
            used += _size(piece)
        elif room > 200:
            diff_parts.append(_fit(piece, room - 60) + f"\n[diff of {path} cut here]\n")
            used = diff_budget
            cut.append(f"{path}: diff cut at the size limit")
        else:
            cut.append(f"{path}: diff left out, size limit reached")
    diff = "<diff>\n" + "".join(diff_parts) + "</diff>\n\n"
    budget -= _size(diff)

    # 2. The spec, which the change is judged against.
    spec_raw = _blob(root, "HEAD", "docs/spec.md")
    spec = spec_raw.decode("utf-8", errors="replace") if spec_raw else "(no docs/spec.md)"
    spec_block = f"<spec>\n{spec}\n</spec>\n\n"
    if _size(spec_block) > budget:
        spec_block = f"<spec>\n{_fit(spec, budget - 60)}\n[spec cut here]\n</spec>\n\n"
        cut.append("docs/spec.md: cut at the size limit")
    budget -= _size(spec_block)

    # 3. Full text of each changed file, for context the diff hides.
    files_parts: list[str] = []
    for status, path in sendable:
        if status == "D":
            continue
        data = _blob(root, "HEAD", path) or b""
        block = f'<file path="{path}">\n{data.decode("utf-8", errors="replace")}\n</file>\n'
        if len(data) > limits.max_file_bytes:
            cut.append(f"{path}: full text over {limits.max_file_bytes} bytes, reviewed from the diff only")
        elif _size(block) > budget:
            cut.append(f"{path}: full text left out, size limit reached (reviewed from the diff only)")
        else:
            files_parts.append(block)
            budget -= _size(block)
    files = "<changed_files>\n" + "".join(files_parts) + "</changed_files>\n\n"

    # 4. The project's file list, so the reviewer knows what exists.
    listing = _git(root, "ls-files", "-z").decode().split("\0")
    tree_lines: list[str] = []
    for p in filter(None, listing):
        if _size(p) + 1 > budget - 40:
            cut.append("file list: shortened at the size limit")
            break
        tree_lines.append(p)
        budget -= _size(p) + 1
    tree = "<project_files>\n" + "\n".join(tree_lines) + "\n</project_files>\n"

    notices = cut + not_sent
    notice = ""
    if notices:
        notice = _fit(
            "\n<not_sent>\n" + "\n".join(f"- {n}" for n in notices) + "\n</not_sent>\n",
            NOTICE_RESERVE - 40,
        )
        if not notice.endswith("</not_sent>\n"):
            notice += "\n[list cut]\n</not_sent>\n"

    return Bundle(text=head + spec_block + diff + files + tree + notice, cut=cut)
