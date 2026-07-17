"""Descriptor-pinned worktree traversal that never follows child links."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Iterator

from automation.brain.python_cache import is_genuine_python_cache
from automation.brain.records import Payload


_PINNED_DIRECTORIES = (
    hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and os.open in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
    and os.scandir in os.supports_fd
)
_WINDOWS = os.name == "nt"


def iter_worktree_payloads(root: Path) -> Iterator[Payload]:
    if _WINDOWS:
        try:
            from automation.brain.windows_filesystem import iter_windows_worktree_payloads
        except (ImportError, AttributeError, OSError):
            yield Payload(".", "worktree", b"", "unsafe-traversal")
            return
        yield from iter_windows_worktree_payloads(root)
        return
    logical_root = root.absolute()
    root = logical_root
    try:
        metadata = root.lstat()
    except OSError:
        yield Payload(".", "worktree", b"", "unreadable")
        return
    if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
        yield Payload(".", "worktree", b"", "symlink")
        return
    if not stat.S_ISDIR(metadata.st_mode):
        yield Payload(".", "worktree", b"", "non-regular")
        return
    canonical_root = Path(os.path.realpath(root))
    try:
        canonical_metadata = canonical_root.lstat()
        same_root = os.path.samestat(metadata, canonical_metadata)
    except (OSError, ValueError):
        yield Payload(".", "worktree", b"", "unreadable")
        return
    if not same_root or not stat.S_ISDIR(canonical_metadata.st_mode):
        yield Payload(".", "worktree", b"", "non-regular")
        return
    root = canonical_root
    metadata = canonical_metadata
    if not _supports_pinned_directories():
        yield Payload(".", "worktree", b"", "unsafe-traversal")
        return

    descriptor, mode = _open_root(root, metadata)
    if descriptor is None:
        yield Payload(".", "worktree", b"", mode)
        return
    payloads: list[tuple[bytes, Payload]] = []
    regular_files: dict[str, tuple[bytes, os.stat_result]] = {}
    try:
        _walk(descriptor, (), payloads, regular_files)
    finally:
        _close(descriptor)
    for _, payload in sorted(payloads, key=lambda item: item[0]):
        if payload.mode == "file" and is_genuine_python_cache(
            root,
            payload.path,
            payload.data,
            regular_files.get,
            logical_root=logical_root,
        ):
            payload = Payload(payload.path, payload.source, payload.data, "generated-python-cache")
        yield payload


def _walk(
    directory_fd: int,
    parents: tuple[str, ...],
    payloads: list[tuple[bytes, Payload]],
    regular_files: dict[str, tuple[bytes, os.stat_result]],
) -> None:
    try:
        entries = list(os.scandir(directory_fd))
    except OSError:
        _append(payloads, parents, b"", "unreadable")
        return
    for entry in entries:
        if not parents and entry.name in {".git", ".worktrees"}:
            continue
        parts = (*parents, entry.name)
        try:
            metadata = os.stat(
                entry.name,
                dir_fd=directory_fd,
                follow_symlinks=False,
            )
        except OSError:
            _append(payloads, parts, b"", "unreadable")
            continue
        if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
            _append(payloads, parts, b"", "symlink")
        elif stat.S_ISDIR(metadata.st_mode):
            child, mode = _open_child(entry.name, directory_fd, metadata)
            if child is None:
                _append(payloads, parts, b"", mode)
                continue
            try:
                _walk(child, parts, payloads, regular_files)
            finally:
                _close(child)
        elif stat.S_ISREG(metadata.st_mode):
            data, mode = _read_regular_at(entry.name, directory_fd, metadata)
            relative = Path(*parts).as_posix()
            if mode == "file":
                regular_files[relative] = (data, metadata)
            _append(payloads, parts, data, mode)
        else:
            _append(payloads, parts, b"", "non-regular")


def _open_root(path: Path, expected: os.stat_result) -> tuple[int | None, str]:
    return _open_directory(path, expected)


def _open_child(
    name: str,
    parent_fd: int,
    expected: os.stat_result,
) -> tuple[int | None, str]:
    return _open_directory(name, expected, dir_fd=parent_fd)


def _open_directory(
    path: str | Path,
    expected: os.stat_result,
    dir_fd: int | None = None,
) -> tuple[int | None, str]:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(path, flags, dir_fd=dir_fd)
    except OSError:
        return None, "unreadable"
    try:
        opened = os.fstat(descriptor)
    except OSError:
        _close(descriptor)
        return None, "unreadable"
    if not stat.S_ISDIR(opened.st_mode) or _is_reparse(opened):
        _close(descriptor)
        return None, "non-regular"
    try:
        same_file = os.path.samestat(expected, opened)
    except (OSError, ValueError):
        same_file = False
    if not same_file:
        _close(descriptor)
        return None, "non-regular"
    return descriptor, "directory"


def _read_regular_at(
    name: str,
    parent_fd: int,
    expected: os.stat_result,
) -> tuple[bytes, str]:
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=parent_fd)
    except OSError:
        return b"", "unreadable"
    return _read_descriptor(descriptor, expected)


def _read_descriptor(descriptor: int, expected: os.stat_result) -> tuple[bytes, str]:
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(expected, opened):
            return b"", "non-regular"
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                return b"".join(chunks), "file"
            chunks.append(chunk)
    except OSError:
        return b"", "unreadable"
    finally:
        _close(descriptor)


def _append(
    payloads: list[tuple[bytes, Payload]],
    parts: tuple[str, ...],
    data: bytes,
    mode: str,
) -> None:
    relative = Path(*parts).as_posix() if parts else "."
    payloads.append((os.fsencode(relative), Payload(relative, "worktree", data, mode)))


def _supports_pinned_directories() -> bool:
    return _PINNED_DIRECTORIES


def _is_reparse(metadata: os.stat_result) -> bool:
    attributes = getattr(metadata, "st_file_attributes", 0)
    marker = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(marker and attributes & marker)


def _close(descriptor: int) -> None:
    try:
        os.close(descriptor)
    except OSError:
        pass
