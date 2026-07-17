"""Enforce committed managed-agent path scopes against the staged diff."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath


AGENT_ID = re.compile(r"^agent:[a-z0-9]+(?:-[a-z0-9]+)*$")
BLOCK = re.compile(
    r"<!-- agent-scopes:v1:start -->\r?\n"
    r"```agent-scopes-v1\r?\n"
    r"(?P<body>.*?)\r?\n"
    r"```\r?\n"
    r"<!-- agent-scopes:v1:end -->",
    re.DOTALL,
)
HEADER = "identity|allowed-prefixes"


def parse_scope_policy(text: str) -> dict[str, tuple[str, ...]]:
    """Parse the single v1 machine block or raise a non-leaking error."""
    matches = list(BLOCK.finditer(text))
    if (
        len(matches) != 1
        or text.count("<!-- agent-scopes:v1:start -->") != 1
        or text.count("<!-- agent-scopes:v1:end -->") != 1
        or text.count("```agent-scopes-v1") != 1
    ):
        raise ValueError("invalid scope policy")

    lines = matches[0].group("body").splitlines()
    if not lines or lines[0] != HEADER:
        raise ValueError("invalid scope policy")

    scopes: dict[str, tuple[str, ...]] = {}
    casefolded: set[str] = set()
    for row in lines[1:]:
        if not row or row.count("|") != 1:
            raise ValueError("invalid scope policy")
        identity, raw_prefixes = row.split("|", 1)
        folded = identity.casefold()
        if folded in casefolded or AGENT_ID.fullmatch(identity) is None:
            raise ValueError("invalid scope policy")
        casefolded.add(folded)
        prefixes = tuple(raw_prefixes.split(","))
        if not prefixes or any(not _valid_prefix(prefix) for prefix in prefixes):
            raise ValueError("invalid scope policy")
        if len(set(prefixes)) != len(prefixes):
            raise ValueError("invalid scope policy")
        scopes[identity] = prefixes
    return scopes


def validate_staged_scope(root: Path, identity: str) -> list[str]:
    """Return one stable error for each staged path outside committed scope."""
    if identity.casefold().startswith("agent:") and not identity.startswith("agent:"):
        return ["scope: malformed agent identity"]
    if not identity.startswith("agent:"):
        return []
    if AGENT_ID.fullmatch(identity) is None:
        return ["scope: malformed agent identity"]

    policy_text = _committed_policy(Path(root))
    if policy_text is None:
        return ["scope: committed policy is unavailable"]
    try:
        scopes = parse_scope_policy(policy_text)
    except ValueError:
        return ["scope: committed policy is invalid"]
    allowed = scopes.get(identity)
    if allowed is None:
        return ["scope: agent identity is not listed in committed policy"]

    paths = _staged_paths(Path(root))
    if paths is None:
        return ["scope: staged diff is unavailable"]
    symlinks = _staged_symlink_endpoints(Path(root), paths)
    if symlinks is None:
        return ["scope: staged path state is unavailable"]
    errors = [
        "scope: staged path is outside allowed prefixes"
        for path in paths
        if not any(path.startswith(prefix) for prefix in allowed)
    ]
    errors.extend("scope: staged symbolic links are not allowed" for _ in symlinks)
    return sorted(errors)


def _valid_prefix(prefix: str) -> bool:
    if (
        not prefix
        or prefix != prefix.strip()
        or prefix.startswith("/")
        or not prefix.endswith("/")
        or "\\" in prefix
        or "@" in prefix
        or any(marker in prefix for marker in "*?[]")
    ):
        return False
    parts = prefix[:-1].split("/")
    return bool(parts) and all(part not in {"", ".", ".."} for part in parts)


def _committed_policy(root: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "show", "HEAD:00-meta/agent-scopes.md"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, UnicodeDecodeError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def _staged_paths(root: Path) -> tuple[str, ...] | None:
    try:
        result = subprocess.run(
            [
                "git",
                "diff",
                "--cached",
                "--name-status",
                "-z",
                "--find-renames",
                "--find-copies",
                "--find-copies-harder",
            ],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    fields = result.stdout.split(b"\0")
    if fields and fields[-1] == b"":
        fields.pop()
    paths: list[str] = []
    index = 0
    try:
        while index < len(fields):
            status = fields[index].decode("ascii")
            index += 1
            path_count = 2 if status.startswith(("R", "C")) else 1
            for _ in range(path_count):
                paths.append(fields[index].decode("utf-8"))
                index += 1
    except (IndexError, UnicodeDecodeError):
        return None
    return tuple(paths)


def _staged_symlink_endpoints(
    root: Path, paths: tuple[str, ...]
) -> frozenset[str] | None:
    index_symlinks = _git_symlinks(root, ["git", "ls-files", "--stage", "-z"])
    head_symlinks = _git_symlinks(root, ["git", "ls-tree", "-rz", "HEAD"])
    if index_symlinks is None or head_symlinks is None:
        return None

    changed = set(paths)
    symlinks = changed & (index_symlinks | head_symlinks)
    for path in changed:
        worktree_state = _worktree_has_symlink(root, path)
        if worktree_state is None:
            return None
        if worktree_state:
            symlinks.add(path)
    return frozenset(symlinks)


def _git_symlinks(root: Path, command: list[str]) -> set[str] | None:
    try:
        result = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None

    symlinks: set[str] = set()
    for record in result.stdout.split(b"\0"):
        if not record:
            continue
        metadata, separator, raw_path = record.partition(b"\t")
        if not separator:
            return None
        mode = metadata.split(b" ", 1)[0]
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError:
            return None
        if mode == b"120000":
            symlinks.add(path)
    return symlinks


def _worktree_has_symlink(root: Path, relative: str) -> bool | None:
    path = PurePosixPath(relative)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return None
    current = root
    if current.is_symlink():
        return True
    for part in path.parts:
        current /= part
        if current.is_symlink():
            return True
    return False
