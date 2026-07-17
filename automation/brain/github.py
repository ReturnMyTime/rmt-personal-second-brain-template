"""Fail-closed GitHub visibility proof for personalized repositories."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import SplitResult, urlsplit


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class PrivateRemoteIdentity:
    owner: str
    repository: str
    origin: str


Runner = Callable[[list[str], Path], CommandResult]

_FIELDS = {"visibility", "nameWithOwner"}
_OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+")
_SCP_ORIGIN = re.compile(r"git" + chr(64) + r"([^:]+):(.+)")
_MAX_JSON_SIZE = 65_536
_MAX_JSON_DEPTH = 16


class _DuplicateKey(ValueError):
    pass


@dataclass(frozen=True)
class _RootGuard:
    requested: Path
    canonical: Path
    identity: tuple[int, int]

    def stable(self) -> bool:
        try:
            requested_metadata = self.requested.lstat()
            if not stat.S_ISDIR(requested_metadata.st_mode):
                return False
            if self.requested.resolve(strict=True) != self.canonical:
                return False
            canonical_metadata = self.canonical.stat(follow_symlinks=False)
        except (OSError, RuntimeError):
            return False
        return stat.S_ISDIR(canonical_metadata.st_mode) and (
            canonical_metadata.st_dev,
            canonical_metadata.st_ino,
        ) == self.identity


def run_command(arguments: list[str], cwd: Path) -> CommandResult:
    """Run an argument-list command with explicit cwd and redacted failures."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in {"GH_HOST", "GH_REPO"}
    }
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GH_HOST": "github.com",
        }
    )
    try:
        process = subprocess.run(
            arguments,
            cwd=cwd,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(127, "", "")
    except OSError:
        return CommandResult(126, "", "")
    try:
        stdout = process.stdout.decode("utf-8", "strict")
        process.stderr.decode("utf-8", "strict")
    except UnicodeDecodeError:
        return CommandResult(125, "", "")
    if process.returncode:
        return CommandResult(process.returncode, "", "")
    return CommandResult(0, stdout, "")


def require_private_remote(root: Path, runner: Runner = run_command) -> list[str]:
    """Return no findings only after GitHub proves origin is private."""
    requested = Path(root)
    guard = _establish_root_guard(requested)
    if guard is None:
        return _finding("repository root is invalid")

    def checked_call(arguments: list[str]) -> CommandResult | None:
        if not guard.stable():
            return None
        response = runner(arguments, guard.canonical)
        if not guard.stable():
            return None
        return response

    git_root = checked_call(["git", "rev-parse", "--show-toplevel"])
    if git_root is None:
        return _finding("repository root is invalid")
    if _unavailable(git_root):
        return _finding("git executable is unavailable")
    if git_root.returncode:
        return _finding("not a Git repository")
    top = _one_output_line(git_root.stdout)
    if top is None:
        return _finding("Git repository root does not match")
    try:
        resolved_top = Path(top).resolve(strict=True)
    except (OSError, RuntimeError):
        return _finding("Git repository root does not match")
    if resolved_top != guard.canonical:
        return _finding("Git repository root does not match")

    remotes_result = checked_call(["git", "remote"])
    if remotes_result is None:
        return _finding("repository root is invalid")
    if _unavailable(remotes_result):
        return _finding("git executable is unavailable")
    if remotes_result.returncode:
        return _finding("remote lookup failed")
    remotes = _output_lines(remotes_result.stdout)
    if remotes != ["origin"]:
        return _finding("origin remote is missing or ambiguous")

    origin_result = checked_call(
        ["git", "remote", "get-url", "--all", "origin"]
    )
    if origin_result is None:
        return _finding("repository root is invalid")
    if _unavailable(origin_result):
        return _finding("git executable is unavailable")
    if origin_result.returncode:
        return _finding("origin lookup failed")
    origin_lines = _output_lines(origin_result.stdout)
    if origin_lines is None or len(origin_lines) != 1:
        return _finding("origin remote is malformed")
    identity = _parse_github_origin(origin_lines[0])
    if identity is None:
        return _finding("origin remote is malformed")
    owner, repository = identity
    name_with_owner = f"{owner}/{repository}"

    authentication = checked_call(
        ["gh", "auth", "status", "--hostname", "github.com", "--active"],
    )
    if authentication is None:
        return _finding("repository root is invalid")
    if _unavailable(authentication):
        return _finding("gh executable is unavailable")
    if authentication.returncode:
        return _finding("GitHub authentication is required")

    lookup = checked_call(
        [
            "gh",
            "repo",
            "view",
            name_with_owner,
            "--json",
            "visibility,nameWithOwner",
        ],
    )
    if lookup is None:
        return _finding("repository root is invalid")
    if _unavailable(lookup):
        return _finding("gh executable is unavailable")
    if lookup.returncode:
        return _finding("repository lookup failed")
    response = _parse_response(lookup.stdout)
    if not guard.stable():
        return _finding("repository root is invalid")
    if response is None:
        return _finding("GitHub response is malformed")
    visibility, reported_identity = response
    if reported_identity.casefold() != name_with_owner.casefold():
        return _finding("GitHub repository identity does not match origin")
    normalized_visibility = visibility.casefold()
    if normalized_visibility == "private":
        return []
    if normalized_visibility == "public":
        return _finding("repository is public")
    if normalized_visibility == "internal":
        return _finding("repository is internal")
    return _finding("repository visibility is unknown")


def _prove_private_remote(
    root: Path, runner: Runner = run_command
) -> tuple[list[str], PrivateRemoteIdentity | None]:
    """Return the public findings plus a normalized, proof-bound identity."""
    captured: dict[str, str] = {}

    def capturing_runner(arguments: list[str], cwd: Path) -> CommandResult:
        response = runner(arguments, cwd)
        if not response.returncode:
            if arguments == ["git", "remote", "get-url", "--all", "origin"]:
                captured["origin"] = response.stdout
            elif arguments[:3] == ["gh", "repo", "view"]:
                captured["lookup"] = response.stdout
        return response

    errors = require_private_remote(root, capturing_runner)
    if errors:
        return errors, None
    origin_lines = _output_lines(captured.get("origin", ""))
    parsed_origin = (
        _parse_github_origin(origin_lines[0])
        if origin_lines is not None and len(origin_lines) == 1
        else None
    )
    response = _parse_response(captured.get("lookup", ""))
    if parsed_origin is None or response is None:
        return _finding("identity binding failed"), None
    owner, repository = parsed_origin
    normalized_owner = owner.casefold()
    normalized_repository = repository.casefold()
    return [], PrivateRemoteIdentity(
        normalized_owner,
        normalized_repository,
        f"github.com/{normalized_owner}/{normalized_repository}",
    )


def _finding(message: str) -> list[str]:
    return sorted({f"github-visibility: {message}"})


def _establish_root_guard(requested: Path) -> _RootGuard | None:
    try:
        requested_metadata = requested.lstat()
        if not stat.S_ISDIR(requested_metadata.st_mode):
            return None
        canonical = requested.resolve(strict=True)
        canonical_metadata = canonical.stat(follow_symlinks=False)
        if not stat.S_ISDIR(canonical_metadata.st_mode):
            return None
    except (OSError, RuntimeError):
        return None
    guard = _RootGuard(
        requested,
        canonical,
        (canonical_metadata.st_dev, canonical_metadata.st_ino),
    )
    return guard if guard.stable() else None


def _unavailable(result: CommandResult) -> bool:
    return result.returncode in {126, 127}


def _output_lines(output: str) -> list[str] | None:
    if any(ord(character) < 32 and character != "\n" for character in output):
        return None
    if any(ord(character) == 127 for character in output):
        return None
    body = output[:-1] if output.endswith("\n") else output
    lines = body.split("\n") if body else []
    if any(not line or line != line.strip() for line in lines):
        return None
    return lines


def _one_output_line(output: str) -> str | None:
    lines = _output_lines(output)
    if lines is None or len(lines) != 1:
        return None
    return lines[0]


def _parse_github_origin(origin: str) -> tuple[str, str] | None:
    if not origin or origin != origin.strip() or _has_control(origin):
        return None
    scp = _SCP_ORIGIN.fullmatch(origin)
    if scp is not None and scp.group(1).casefold() == "github.com":
        path = scp.group(2)
    else:
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return None
        path = _github_url_path(parsed)
        if path is None:
            return None
    if path.endswith(".git"):
        path = path[:-4]
    parts = path.strip("/").split("/")
    if len(parts) != 2:
        return None
    owner, repository = parts
    if not _OWNER.fullmatch(owner) or not _REPOSITORY.fullmatch(repository):
        return None
    if repository in {".", ".."}:
        return None
    return owner, repository


def _github_url_path(parsed: SplitResult) -> str | None:
    try:
        port = parsed.port
    except ValueError:
        return None
    if parsed.hostname is None or parsed.hostname.casefold() != "github.com":
        return None
    if parsed.query or parsed.fragment:
        return None
    if parsed.scheme.casefold() == "https":
        has_userinfo = parsed.username is not None or parsed.password is not None
        if has_userinfo or port not in {None, 443}:
            return None
    elif parsed.scheme.casefold() == "ssh":
        if (
            parsed.username != "git"
            or parsed.password is not None
            or port not in {None, 22}
        ):
            return None
    else:
        return None
    return parsed.path


def _parse_response(output: str) -> tuple[str, str] | None:
    if not _within_json_limits(output):
        return None
    try:
        payload = json.loads(output, object_pairs_hook=_unique_object)
    except (
        ValueError,
        TypeError,
        UnicodeError,
        RecursionError,
        MemoryError,
    ):
        return None
    if not isinstance(payload, dict) or set(payload) != _FIELDS:
        return None
    visibility = payload.get("visibility")
    identity = payload.get("nameWithOwner")
    if not isinstance(visibility, str) or not isinstance(identity, str):
        return None
    if visibility != visibility.strip() or _has_control(visibility):
        return None
    parsed_identity = _parse_identity(identity)
    if parsed_identity is None:
        return None
    return visibility, f"{parsed_identity[0]}/{parsed_identity[1]}"


def _within_json_limits(output: str) -> bool:
    if len(output) > _MAX_JSON_SIZE:
        return False
    try:
        if len(output.encode("utf-8", "strict")) > _MAX_JSON_SIZE:
            return False
    except (UnicodeError, MemoryError):
        return False
    depth = 0
    in_string = False
    escaped = False
    for character in output:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
            if depth > _MAX_JSON_DEPTH:
                return False
        elif character in "]}":
            depth -= 1
            if depth < 0:
                return False
    return not in_string and not escaped and depth == 0


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey
        result[key] = value
    return result


def _parse_identity(identity: str) -> tuple[str, str] | None:
    if identity != identity.strip() or _has_control(identity):
        return None
    parts = identity.split("/")
    if len(parts) != 2:
        return None
    owner, repository = parts
    if not _OWNER.fullmatch(owner) or not _REPOSITORY.fullmatch(repository):
        return None
    if repository in {".", ".."}:
        return None
    return owner, repository


def _has_control(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)
