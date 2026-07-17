"""Private filesystem and Git primitives for transactional bootstrap."""

from __future__ import annotations

import contextlib
import os
import re
import stat
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Iterator


@dataclass(frozen=True)
class RootGuard:
    requested: Path
    canonical: Path
    identity: tuple[int, int]

    def stable(self) -> bool:
        try:
            metadata = self.requested.lstat()
            canonical = self.requested.resolve(strict=True)
            current = self.canonical.stat(follow_symlinks=False)
        except (OSError, RuntimeError):
            return False
        return (
            stat.S_ISDIR(metadata.st_mode)
            and not stat.S_ISLNK(metadata.st_mode)
            and not _is_reparse(metadata)
            and canonical == self.canonical
            and stat.S_ISDIR(current.st_mode)
            and (current.st_dev, current.st_ino) == self.identity
        )


@dataclass(frozen=True)
class TrackedFile:
    data: bytes
    mode: int
    index_mode: int
    oid: str
    identity: object


_DIR_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


def _snapshot_component_hook(relative: str, component: str) -> None:
    """Test seam for adversarial parent-mapping changes."""


def establish_root(root: Path) -> RootGuard:
    requested = Path(root).absolute()
    try:
        metadata = requested.lstat()
        canonical = requested.resolve(strict=True)
        canonical_metadata = canonical.stat(follow_symlinks=False)
    except (OSError, RuntimeError) as error:
        raise RuntimeError("repository-root: invalid") from error
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or stat.S_ISLNK(metadata.st_mode)
        or _is_reparse(metadata)
        or not stat.S_ISDIR(canonical_metadata.st_mode)
    ):
        raise RuntimeError("repository-root: invalid")
    return RootGuard(
        requested,
        canonical,
        (canonical_metadata.st_dev, canonical_metadata.st_ino),
    )


def require_clean_tracked(root: Path, guard: RootGuard) -> None:
    top = _git(root, ["rev-parse", "--show-toplevel"])
    try:
        reported = Path(os.fsdecode(top.strip())).resolve(strict=True)
    except (OSError, RuntimeError, UnicodeError) as error:
        raise RuntimeError("repository-state: root mismatch") from error
    if reported != guard.canonical or not guard.stable():
        raise RuntimeError("repository-state: root mismatch")
    status = _git(root, ["status", "--porcelain=v1", "-z", "--untracked-files=no"])
    if status:
        raise RuntimeError("repository-state: tracked changes present")
    tracked_snapshot(root, guard)


def tracked_snapshot(root: Path, guard: RootGuard) -> dict[str, TrackedFile]:
    raw = _git(root, ["ls-files", "--stage", "-z"])
    records: list[tuple[str, int, str]] = []
    aliases: set[str] = set()
    for record in raw.split(b"\0"):
        if not record:
            continue
        header, separator, raw_path = record.partition(b"\t")
        fields = header.split()
        if not separator or len(fields) != 3 or fields[2] != b"0":
            raise RuntimeError("tracked-snapshot: malformed index")
        try:
            relative = raw_path.decode("utf-8", "strict")
            mode_text = fields[0].decode("ascii", "strict")
            oid = fields[1].decode("ascii", "strict")
        except UnicodeError as error:
            raise RuntimeError("tracked-snapshot: unsupported path") from error
        if (
            mode_text not in {"100644", "100755"}
            or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid)
            or not safe_relative(relative)
        ):
            raise RuntimeError("tracked-snapshot: unsupported entry")
        alias = unicodedata.normalize("NFC", relative).casefold()
        if alias in aliases:
            raise RuntimeError("tracked-snapshot: path collision")
        aliases.add(alias)
        records.append((relative, int(mode_text[-3:], 8), oid))

    blobs = _git_blobs(root, {oid for _, _, oid in records})
    if os.name == "nt":
        worktree = _read_windows_snapshot(
            guard.canonical, {relative: mode for relative, mode, _ in records}
        )
    else:
        worktree = _read_posix_snapshot(guard, [item[0] for item in records])
    result: dict[str, TrackedFile] = {}
    for relative, index_mode, oid in sorted(records):
        if not guard.stable():
            raise RuntimeError("repository-root: changed")
        if os.name == "nt":
            windows_entry = worktree[relative]
            data = windows_entry.data
            # Windows checkout mode is Git index policy, not filesystem identity.
            actual_mode = index_mode
            identity = windows_entry.state
        else:
            data, actual_mode, identity = worktree[relative]
        index_data = blobs[oid]
        if data != index_data:
            raise RuntimeError("tracked-snapshot: worktree bytes differ from index")
        if (
            os.name != "nt"
            and bool(actual_mode & 0o111) != bool(index_mode & 0o111)
        ):
            raise RuntimeError("tracked-snapshot: mode mismatch")
        result[relative] = TrackedFile(
            index_data,
            actual_mode,
            index_mode,
            oid,
            identity,
        )
    if not guard.stable():
        raise RuntimeError("repository-root: changed")
    return result


@contextlib.contextmanager
def candidate_tree(
    snapshot: dict[str, TrackedFile], candidate: dict[str, bytes]
) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="brain-bootstrap-candidate-") as temporary:
        root = Path(temporary) / "repository"
        root.mkdir(mode=0o700)
        for relative, entry in snapshot.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(candidate.get(relative, entry.data))
            path.chmod(entry.mode)
        _git(root, ["init", "--quiet"])
        _git(root, ["add", "--all"])
        yield root


def transactional_apply(
    root: Path,
    candidate: dict[str, bytes],
    expected_paths: tuple[str, ...],
    replace: Callable[[str | os.PathLike[str], str | os.PathLike[str]], None],
    validate_applied: Callable[[], list[str]] | None = None,
) -> None:
    from automation.brain.bootstrap_apply import apply_transaction

    guard = establish_root(root)
    snapshot = tracked_snapshot(root, guard)
    if tuple(sorted(candidate)) != expected_paths:
        raise RuntimeError("candidate-shape: path set mismatch")
    if any(relative not in snapshot for relative in expected_paths):
        raise RuntimeError("candidate-shape: target is not tracked")
    originals = {relative: snapshot[relative] for relative in expected_paths}
    apply_transaction(
        root,
        guard,
        originals,
        candidate,
        expected_paths,
        replace,
        validate_applied,
    )


def safe_relative(value: str) -> bool:
    if not value or "\\" in value or "\x00" in value:
        return False
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        return False
    path = PurePosixPath(value)
    return (
        not path.is_absolute()
        and path.as_posix() == value
        and all(part not in {"", ".", "..", ".git"} for part in path.parts)
    )


def _read_posix_snapshot(
    guard: RootGuard, relatives: list[str]
) -> dict[str, tuple[bytes, int, object]]:
    try:
        root_descriptor = os.open(guard.canonical, _DIR_FLAGS)
    except OSError as error:
        raise RuntimeError("tracked-snapshot: root unavailable") from error
    try:
        root_metadata = os.fstat(root_descriptor)
        if (
            not stat.S_ISDIR(root_metadata.st_mode)
            or (root_metadata.st_dev, root_metadata.st_ino) != guard.identity
        ):
            raise RuntimeError("tracked-snapshot: root changed")
        return {
            relative: _read_regular_at(root_descriptor, relative)
            for relative in relatives
        }
    except OSError as error:
        raise RuntimeError("tracked-snapshot: unsafe traversal") from error
    finally:
        os.close(root_descriptor)


def _read_regular_at(
    root_descriptor: int, relative: str
) -> tuple[bytes, int, object]:
    parts = PurePosixPath(relative).parts
    parent_descriptor = os.dup(root_descriptor)
    parent_identities: list[tuple[str, tuple[int, int]]] = []
    try:
        for part in parts[:-1]:
            next_descriptor = os.open(part, _DIR_FLAGS, dir_fd=parent_descriptor)
            metadata = os.fstat(next_descriptor)
            if not stat.S_ISDIR(metadata.st_mode) or _is_reparse(metadata):
                os.close(next_descriptor)
                raise RuntimeError("tracked-snapshot: directory required")
            os.close(parent_descriptor)
            parent_descriptor = next_descriptor
            parent_identities.append((part, (metadata.st_dev, metadata.st_ino)))
            _snapshot_component_hook(relative, part)
        descriptor = os.open(
            parts[-1],
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent_descriptor,
        )
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode) or _is_reparse(metadata):
                raise RuntimeError("tracked-snapshot: regular file required")
            with os.fdopen(descriptor, "rb", closefd=False) as handle:
                data = handle.read()
            identity = _stat_identity(metadata)
        finally:
            os.close(descriptor)
        if not _mapping_stable(
            root_descriptor, parent_identities, parts[-1], identity
        ):
            raise RuntimeError("tracked-snapshot: path changed during read")
        return data, stat.S_IMODE(metadata.st_mode), identity
    finally:
        os.close(parent_descriptor)


def _mapping_stable(
    root_descriptor: int,
    parents: list[tuple[str, tuple[int, int]]],
    basename: str,
    expected: tuple[int, int, int, int],
) -> bool:
    descriptor = os.dup(root_descriptor)
    try:
        for part, identity in parents:
            next_descriptor = os.open(part, _DIR_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
            metadata = os.fstat(descriptor)
            if (metadata.st_dev, metadata.st_ino) != identity:
                return False
        current = os.open(
            basename,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=descriptor,
        )
        try:
            return _stat_identity(os.fstat(current)) == expected
        finally:
            os.close(current)
    except OSError:
        return False
    finally:
        os.close(descriptor)


def _stat_identity(metadata: os.stat_result) -> tuple[int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_size,
        metadata.st_mtime_ns,
    )


def _read_windows_snapshot(
    root: Path, modes: dict[str, int]
) -> dict[str, object]:
    from automation.brain.windows_snapshot import read_windows_tracked_files

    return read_windows_tracked_files(root, modes)


def _is_reparse(metadata: os.stat_result) -> bool:
    return bool(getattr(metadata, "st_file_attributes", 0) & 0x400)


def _git_blobs(root: Path, object_ids: set[str]) -> dict[str, bytes]:
    ordered = sorted(object_ids)
    try:
        process = subprocess.run(
            ["git", "--no-replace-objects", "-C", os.fspath(root), "cat-file", "--batch"],
            env=_git_environment(),
            input="".join(f"{oid}\n" for oid in ordered).encode("ascii"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as error:
        raise RuntimeError("git-read: unavailable") from error
    if process.returncode:
        raise RuntimeError("git-read: failed")
    output = process.stdout
    cursor = 0
    result: dict[str, bytes] = {}
    for expected in ordered:
        line_end = output.find(b"\n", cursor)
        if line_end < 0:
            raise RuntimeError("tracked-snapshot: malformed object batch")
        fields = output[cursor:line_end].split()
        if len(fields) != 3 or fields[0] != expected.encode() or fields[1] != b"blob":
            raise RuntimeError("tracked-snapshot: malformed object batch")
        try:
            size = int(fields[2])
        except ValueError as error:
            raise RuntimeError("tracked-snapshot: malformed object batch") from error
        start = line_end + 1
        end = start + size
        if end >= len(output) or output[end:end + 1] != b"\n":
            raise RuntimeError("tracked-snapshot: malformed object batch")
        result[expected] = output[start:end]
        cursor = end + 1
    if cursor != len(output):
        raise RuntimeError("tracked-snapshot: malformed object batch")
    return result


def _git(root: Path, arguments: list[str], stdin: bytes | None = None) -> bytes:
    environment = _git_environment()
    try:
        process = subprocess.run(
            ["git", "--no-replace-objects", "-C", os.fspath(root), *arguments],
            env=environment,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as error:
        raise RuntimeError("git-read: unavailable") from error
    if process.returncode:
        raise RuntimeError("git-read: failed")
    return process.stdout


def _git_environment() -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR"}
    }
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_REPLACE_OBJECTS": "1",
        }
    )
    return environment
