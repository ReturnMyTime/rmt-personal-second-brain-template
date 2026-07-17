"""Handle-pinned tracked-file snapshot for Windows bootstrap planning."""

from __future__ import annotations

import ntpath
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from automation.brain.windows_filesystem import (
    FILE_ATTRIBUTE_READONLY,
    HandleInfo,
    _path_within_root,
)


@dataclass(frozen=True)
class WindowsFileState:
    identity: tuple[int, int | bytes]
    size: int
    change_token: int
    readonly: bool


@dataclass(frozen=True)
class WindowsTrackedFile:
    data: bytes
    index_mode: int
    state: WindowsFileState

    @property
    def identity(self) -> WindowsFileState:
        return self.state

    @property
    def mode(self) -> int:
        return self.index_mode


@dataclass(frozen=True)
class _DirectoryLock:
    handle: object
    info: HandleInfo
    final_path: str


def read_windows_tracked_files(
    root: Path, modes: dict[str, int], backend=None
) -> dict[str, WindowsTrackedFile]:
    """Read tracked files only after every handle proves root containment."""
    if backend is None:
        if os.name != "nt":
            raise RuntimeError("tracked-snapshot: Windows handles unavailable")
        try:
            from automation.brain.windows_filesystem import _CtypesBackend

            backend = _CtypesBackend()
        except (AttributeError, OSError) as error:
            raise RuntimeError("tracked-snapshot: Windows handles unavailable") from error
    root_path = os.path.abspath(root) if os.name == "nt" else os.fspath(root)
    root_path = root_path.replace("/", "\\")
    root_handle = backend.open(root_path, read=False, pin_directory=True)
    if root_handle is None:
        raise RuntimeError("tracked-snapshot: Windows root unavailable")
    locks: list[_DirectoryLock] = []
    try:
        root_info = backend.info(root_handle)
        root_final = backend.final_path(root_handle)
        if not root_info.is_directory or root_info.is_reparse:
            raise RuntimeError("tracked-snapshot: unsafe Windows root")
        locks.append(_DirectoryLock(root_handle, root_info, root_final))
        _lock_components(root_path, root_final, modes, backend, locks)
        result = {
            relative: _read_tracked(
                ntpath.join(root_path, *PurePosixPath(relative).parts),
                root_final,
                modes[relative],
                backend,
            )
            for relative in sorted(modes)
        }
        if not _locks_stable(locks, root_final, backend):
            raise RuntimeError("tracked-snapshot: Windows parent changed")
        return result
    except (OSError, ValueError) as error:
        raise RuntimeError("tracked-snapshot: unsafe Windows traversal") from error
    finally:
        if not locks:
            backend.close(root_handle)
        for locked in reversed(locks):
            backend.close(locked.handle)


def _lock_components(root_path, root_final, modes, backend, locks) -> None:
    cumulative: set[tuple[str, ...]] = set()
    for relative in modes:
        parts = PurePosixPath(relative).parts[:-1]
        cumulative.update(parts[:index] for index in range(1, len(parts) + 1))
    for parts in sorted(cumulative):
        path = ntpath.join(root_path, *parts)
        handle = backend.open(path, read=False, pin_directory=True)
        if handle is None:
            raise RuntimeError("tracked-snapshot: Windows parent unavailable")
        try:
            info = backend.info(handle)
            final_path = backend.final_path(handle)
            if (
                not info.is_directory
                or info.is_reparse
                or not _path_within_root(final_path, root_final)
            ):
                raise RuntimeError("tracked-snapshot: unsafe Windows parent")
        except Exception:
            backend.close(handle)
            raise
        locks.append(_DirectoryLock(handle, info, final_path))


def read_windows_file(
    path, root_final: str, backend
) -> tuple[bytes, WindowsFileState]:
    """Read one contained regular file and derive state from the same handle."""
    handle = backend.open(path, read=True)
    if handle is None:
        raise RuntimeError("tracked-snapshot: Windows file unavailable")
    try:
        info = backend.info(handle)
        final_path = backend.final_path(handle)
        if (
            info.is_directory
            or info.is_reparse
            or not _path_within_root(final_path, root_final)
        ):
            raise RuntimeError("tracked-snapshot: unsafe Windows file")
        data = backend.read(handle, info)
        if backend.info(handle) != info:
            raise RuntimeError("tracked-snapshot: Windows file changed")
        return data, windows_file_state(info)
    finally:
        backend.close(handle)


def _read_tracked(path, root_final, mode, backend) -> WindowsTrackedFile:
    data, state = read_windows_file(path, root_final, backend)
    return WindowsTrackedFile(data, mode, state)


def windows_file_state(info: HandleInfo) -> WindowsFileState:
    return WindowsFileState(
        info.identity,
        info.size,
        info.change_token,
        bool(info.attributes & FILE_ATTRIBUTE_READONLY),
    )


def _locks_stable(locks, root_final, backend) -> bool:
    try:
        return all(
            backend.info(locked.handle) == locked.info
            and backend.final_path(locked.handle) == locked.final_path
            and _path_within_root(locked.final_path, root_final)
            for locked in locks
        )
    except (OSError, ValueError):
        return False
