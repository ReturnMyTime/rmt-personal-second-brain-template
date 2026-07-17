"""Handle-locked, backup-before-install bootstrap transaction for Windows."""

from __future__ import annotations

import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

from automation.brain.bootstrap_files import RootGuard, TrackedFile
from automation.brain.windows_filesystem import _path_within_root
from automation.brain.windows_snapshot import WindowsFileState, read_windows_file


Replace = Callable[[str | os.PathLike[str], str | os.PathLike[str]], None]


@dataclass(frozen=True)
class _LockedDirectory:
    path: Path
    handle: object
    info: object
    final_path: str


@dataclass(frozen=True)
class _Backup:
    path: Path
    data: bytes
    state: WindowsFileState


def apply_windows_transaction(
    root: Path,
    guard: RootGuard,
    originals: dict[str, TrackedFile],
    candidate: dict[str, bytes],
    paths: tuple[str, ...],
    replace: Replace,
    backend=None,
    validate_applied: Callable[[], list[str]] | None = None,
) -> None:
    """Apply while no-share-delete handles pin root and every target parent."""
    backend = _load_backend() if backend is None else backend
    locks = _lock_directories(root, paths, backend)
    staged: dict[str, Path] = {}
    reserved: dict[str, Path] = {}
    backups: dict[str, _Backup] = {}
    installed: list[str] = []
    try:
        if not _locks_stable(root, guard, locks, backend):
            raise RuntimeError("apply: Windows confinement unavailable")
        root_final = locks["."].final_path
        _verify_originals(root, root_final, originals, paths, backend)
        for relative in paths:
            staged[relative] = _stage(
                root, candidate[relative], _state(originals[relative]).readonly
            )
        try:
            for relative in paths:
                if not _locks_stable(root, guard, locks, backend):
                    raise RuntimeError("parent identity changed")
                target = root / relative
                reservation = _reserve(target.parent)
                reserved[relative] = reservation
                replace(target, reservation)
                expected = originals[relative]
                backups[relative] = _Backup(
                    reservation,
                    expected.data,
                    _state(expected),
                )
                reserved.pop(relative, None)
                data, state = read_windows_file(reservation, root_final, backend)
                if (
                    data != expected.data
                    or state != _state(expected)
                ):
                    raise RuntimeError("target changed before atomic backup")
                replace(staged[relative], target)
                if (
                    not _locks_stable(root, guard, locks, backend)
                    or not _matches_candidate(
                        target,
                        candidate[relative],
                        _state(expected).readonly,
                        root_final,
                        backend,
                    )
                ):
                    raise RuntimeError("parent identity changed")
                installed.append(relative)
            if not _cleanup_paths(staged) or not _cleanup_paths(reserved):
                raise RuntimeError("staging cleanup failed")
            if not _locks_stable(root, guard, locks, backend):
                raise RuntimeError("parent identity changed")
            if validate_applied is not None and validate_applied():
                raise RuntimeError("post-apply validation failed")
            if not _cleanup_backups(backups):
                raise RuntimeError("backup cleanup failed")
        except Exception as error:
            rollback_failed = not _rollback(
                root,
                root_final,
                backups,
                originals,
                candidate,
                installed,
                replace,
                backend,
            )
            cleanup_failed = (
                not _cleanup_paths(staged)
                or not _cleanup_paths(reserved)
                or not _cleanup_backup_paths(backups)
            )
            if rollback_failed or cleanup_failed:
                raise RuntimeError("apply: Windows confinement and rollback failed") from error
            raise RuntimeError("apply: replacement failed; originals restored") from error
    finally:
        _cleanup_paths(staged)
        _cleanup_paths(reserved)
        _cleanup_backup_paths(backups)
        for locked in reversed(tuple(locks.values())):
            backend.close(locked.handle)


def _load_backend():
    if os.name != "nt":
        raise RuntimeError("apply: Windows handle locking is unavailable")
    try:
        from automation.brain.windows_filesystem import _CtypesBackend

        return _CtypesBackend()
    except (AttributeError, OSError) as error:
        raise RuntimeError("apply: Windows handle locking is unavailable") from error


def _lock_directories(root: Path, paths: tuple[str, ...], backend):
    locked = {}
    try:
        root_lock = _open_lock(root, backend)
        locked["."] = root_lock
        parents: set[str] = set()
        for path in paths:
            parts = PurePosixPath(path).parts[:-1]
            parents.update(
                PurePosixPath(*parts[:index]).as_posix()
                for index in range(1, len(parts) + 1)
            )
        for relative in sorted(parents):
            current = _open_lock(root / relative, backend)
            if not _path_within_root(current.final_path, root_lock.final_path):
                backend.close(current.handle)
                raise RuntimeError("apply: Windows parent escapes root")
            locked[relative] = current
        return locked
    except Exception:
        for current in locked.values():
            backend.close(current.handle)
        raise


def _open_lock(path: Path, backend) -> _LockedDirectory:
    handle = backend.open(str(path), read=False, pin_directory=True)
    if handle is None:
        raise RuntimeError("apply: Windows directory lock failed")
    try:
        info = backend.info(handle)
        final_path = backend.final_path(handle)
        if not info.is_directory or info.is_reparse:
            raise RuntimeError("apply: unsafe Windows directory")
        return _LockedDirectory(path, handle, info, final_path)
    except Exception:
        backend.close(handle)
        raise


def _locks_stable(root: Path, guard: RootGuard, locks, backend) -> bool:
    if not guard.stable():
        return False
    root_final = locks["."].final_path
    try:
        return all(
            _same_locked_directory(backend.info(current.handle), current.info)
            and backend.final_path(current.handle) == current.final_path
            and _path_within_root(current.final_path, root_final)
            for current in locks.values()
        )
    except (OSError, ValueError):
        return False


def _same_locked_directory(actual, expected) -> bool:
    """Compare immutable mapping identity, not mutable directory timestamps."""
    return (
        actual.identity == expected.identity
        and actual.is_directory
        and expected.is_directory
        and not actual.is_reparse
        and not expected.is_reparse
    )


def _stage(root: Path, data: bytes, readonly: bool) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=".bootstrap-stage-", dir=root)
    path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        path.chmod(stat.S_IREAD if readonly else stat.S_IREAD | stat.S_IWRITE)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _reserve(parent: Path) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=".bootstrap-backup-", dir=parent)
    os.close(descriptor)
    return Path(name)


def _rollback(
    root: Path,
    root_final: str,
    backups: dict[str, _Backup],
    originals: dict[str, TrackedFile],
    candidate: dict[str, bytes],
    installed: list[str],
    replace: Replace,
    backend,
) -> bool:
    success = True
    order = tuple(dict.fromkeys((*backups, *installed)))
    for relative in reversed(order):
        backup = backups.get(relative)
        target = root / relative
        expected = originals[relative]
        if _handle_exists(target, backend) and not _matches_candidate(
            target,
            candidate[relative],
            _state(expected).readonly,
            root_final,
            backend,
        ):
            success = False
            continue
        try:
            if backup is not None:
                _make_writable(target)
                replace(backup.path, target)
                backups.pop(relative, None)
            else:
                success = False
                continue
            if not _matches_original(
                target, backup.data, backup.state, root_final, backend
            ):
                success = False
        except (OSError, RuntimeError):
            success = False
    return success


def _cleanup_paths(paths: dict[str, Path]) -> bool:
    success = True
    for relative, path in tuple(paths.items()):
        try:
            _make_writable(path)
            path.unlink(missing_ok=True)
            paths.pop(relative, None)
        except OSError:
            success = False
    return success


def _cleanup_backups(backups: dict[str, _Backup]) -> bool:
    for relative in tuple(backups):
        backup = backups[relative]
        try:
            _make_writable(backup.path)
            backup.path.unlink(missing_ok=True)
            backups.pop(relative, None)
        except OSError:
            _restore_readonly(backup)
            return False
    return True


def _cleanup_backup_paths(backups: dict[str, _Backup]) -> bool:
    success = True
    for relative, backup in tuple(backups.items()):
        try:
            _make_writable(backup.path)
            backup.path.unlink(missing_ok=True)
            backups.pop(relative, None)
        except OSError:
            _restore_readonly(backup)
            success = False
    return success


def _matches_candidate(
    path: Path,
    data: bytes,
    readonly: bool,
    root_final: str,
    backend,
) -> bool:
    try:
        current, state = read_windows_file(path, root_final, backend)
    except (OSError, RuntimeError):
        return False
    return current == data and state.readonly == readonly


def _matches_original(
    path: Path,
    data: bytes,
    expected: WindowsFileState,
    root_final: str,
    backend,
) -> bool:
    try:
        current, state = read_windows_file(path, root_final, backend)
    except (OSError, RuntimeError):
        return False
    return current == data and state == expected


def _verify_originals(root, root_final, originals, paths, backend) -> None:
    for relative in paths:
        expected = originals[relative]
        if not _matches_original(
            root / relative,
            expected.data,
            _state(expected),
            root_final,
            backend,
        ):
            raise RuntimeError("apply: Windows target changed before staging")


def _state(entry) -> WindowsFileState:
    state = getattr(entry, "state", getattr(entry, "identity", None))
    if not isinstance(state, WindowsFileState):
        raise RuntimeError("apply: Windows state unavailable")
    return state


def _handle_exists(path: Path, backend) -> bool:
    handle = backend.open(str(path), read=False)
    if handle is None:
        return False
    backend.close(handle)
    return True


def _make_writable(path: Path) -> None:
    try:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
    except FileNotFoundError:
        pass


def _restore_readonly(backup: _Backup) -> None:
    if backup.state.readonly:
        try:
            backup.path.chmod(stat.S_IREAD)
        except OSError:
            pass
