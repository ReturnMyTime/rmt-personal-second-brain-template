"""Pinned-directory transaction engine for bootstrap personalization."""

from __future__ import annotations

import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

from automation.brain.bootstrap_files import RootGuard, TrackedFile


Replace = Callable[[str | os.PathLike[str], str | os.PathLike[str]], None]
_ORIGINAL_REPLACE = os.replace
_DIR_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


@dataclass
class _ParentPin:
    relative: str
    descriptor: int
    identity: tuple[int, int]

    def close(self) -> None:
        os.close(self.descriptor)

    def path_matches(self, root_descriptor: int) -> bool:
        descriptor = os.dup(root_descriptor)
        try:
            if self.relative != ".":
                for part in PurePosixPath(self.relative).parts:
                    next_descriptor = os.open(part, _DIR_FLAGS, dir_fd=descriptor)
                    os.close(descriptor)
                    descriptor = next_descriptor
            metadata = os.fstat(descriptor)
            return (
                stat.S_ISDIR(metadata.st_mode)
                and (metadata.st_dev, metadata.st_ino) == self.identity
            )
        except OSError:
            return False
        finally:
            os.close(descriptor)


@dataclass(frozen=True)
class _Backup:
    name: str
    data: bytes
    mode: int
    identity: tuple[int, int, int, int]


def apply_transaction(
    root: Path,
    guard: RootGuard,
    originals: dict[str, TrackedFile],
    candidate: dict[str, bytes],
    expected_paths: tuple[str, ...],
    replace: Replace,
    validate_applied: Callable[[], list[str]] | None = None,
) -> None:
    """Apply with descriptor-relative staging, replacement, and rollback."""
    if not _supports_pinned_directories():
        from automation.brain.bootstrap_apply_windows import apply_windows_transaction

        apply_windows_transaction(
            root,
            guard,
            originals,
            candidate,
            expected_paths,
            replace,
            validate_applied=validate_applied,
        )
        return
    root_descriptor = os.open(root, _DIR_FLAGS)
    pins: dict[str, _ParentPin] = {}
    staged: dict[str, str] = {}
    reserved: dict[str, str] = {}
    backups: dict[str, _Backup] = {}
    installed: list[str] = []
    confinement_failed = False
    try:
        root_metadata = os.fstat(root_descriptor)
        if (root_metadata.st_dev, root_metadata.st_ino) != guard.identity:
            raise RuntimeError("apply: confinement unavailable")
        pins = _pin_parents(root_descriptor, expected_paths)
        _verify_originals(pins, originals, expected_paths)
        try:
            for relative in expected_paths:
                pin = pins[_parent(relative)]
                staged[relative] = _stage(
                    pin, candidate[relative], originals[relative].mode
                )
            for relative in expected_paths:
                pin = pins[_parent(relative)]
                if not _all_paths_match(root_descriptor, guard, pins):
                    confinement_failed = True
                    raise RuntimeError("parent path changed")
                backup_name = _reserve(pin, ".bootstrap-backup-")
                reserved[relative] = backup_name
                os.replace(
                    _basename(relative),
                    backup_name,
                    src_dir_fd=pin.descriptor,
                    dst_dir_fd=pin.descriptor,
                )
                expected = originals[relative]
                backups[relative] = _Backup(
                    backup_name, expected.data, expected.mode, expected.identity
                )
                reserved.pop(relative, None)
                metadata, backup_data = _read(pin, backup_name)
                if (
                    backup_data != expected.data
                    or stat.S_IMODE(metadata.st_mode) != expected.mode
                    or _identity(metadata) != expected.identity
                ):
                    raise RuntimeError("target changed before atomic backup")
                _replace_one(root, pin, relative, staged[relative], replace)
                if (
                    not _all_paths_match(root_descriptor, guard, pins)
                    or not _matches(
                        pin,
                        _basename(relative),
                        candidate[relative],
                        originals[relative].mode,
                    )
                ):
                    confinement_failed = True
                    raise RuntimeError("parent path changed")
                installed.append(relative)
            if not _all_paths_match(root_descriptor, guard, pins):
                confinement_failed = True
                raise RuntimeError("parent path changed")
            _sync_pins(pins)
            if validate_applied is not None and validate_applied():
                raise RuntimeError("post-apply validation failed")
            if not _cleanup(pins, staged) or not _cleanup(pins, reserved):
                raise RuntimeError("staging cleanup failed")
            if not _cleanup_backups(pins, backups):
                raise RuntimeError("backup cleanup failed")
            _sync_pins(pins)
        except Exception as error:
            confinement_failed = confinement_failed or not _all_paths_match(
                root_descriptor, guard, pins
            )
            rollback_failed = not _rollback_backups(
                pins, backups, originals, candidate, installed
            )
            cleanup_failed = (
                not _cleanup(pins, staged)
                or not _cleanup(pins, reserved)
                or not _cleanup_backup_names(pins, backups)
            )
            try:
                _sync_pins(pins)
            except OSError:
                rollback_failed = True
            confinement_failed = confinement_failed or not _all_paths_match(
                root_descriptor, guard, pins
            )
            if rollback_failed or cleanup_failed:
                label = "confinement and rollback" if confinement_failed else "replacement and rollback"
                raise RuntimeError(f"apply: {label} failed") from error
            if confinement_failed:
                raise RuntimeError(
                    "apply: confinement failed; originals restored in pinned directories"
                ) from error
            raise RuntimeError("apply: replacement failed; originals restored") from error
    finally:
        _cleanup(pins, staged)
        _cleanup(pins, reserved)
        _cleanup_backup_names(pins, backups)
        for pin in pins.values():
            try:
                pin.close()
            except OSError:
                pass
        try:
            os.close(root_descriptor)
        except OSError:
            pass


def _pin_parents(
    root_descriptor: int, expected_paths: tuple[str, ...]
) -> dict[str, _ParentPin]:
    pins: dict[str, _ParentPin] = {}
    try:
        for relative in sorted({_parent(path) for path in expected_paths}):
            descriptor = os.dup(root_descriptor)
            try:
                if relative != ".":
                    for part in PurePosixPath(relative).parts:
                        next_descriptor = os.open(part, _DIR_FLAGS, dir_fd=descriptor)
                        os.close(descriptor)
                        descriptor = next_descriptor
            except Exception:
                os.close(descriptor)
                raise
            metadata = os.fstat(descriptor)
            if not stat.S_ISDIR(metadata.st_mode):
                os.close(descriptor)
                raise RuntimeError("apply: parent is not a directory")
            pins[relative] = _ParentPin(
                relative, descriptor, (metadata.st_dev, metadata.st_ino)
            )
        return pins
    except Exception:
        for pin in pins.values():
            pin.close()
        raise


def _verify_originals(
    pins: dict[str, _ParentPin],
    originals: dict[str, TrackedFile],
    paths: tuple[str, ...],
) -> None:
    for relative in paths:
        pin = pins[_parent(relative)]
        metadata, data = _read(pin, _basename(relative))
        expected = originals[relative]
        identity = (
            metadata.st_dev,
            metadata.st_ino,
            metadata.st_size,
            metadata.st_mtime_ns,
        )
        if (
            identity != expected.identity
            or data != expected.data
            or stat.S_IMODE(metadata.st_mode) != expected.mode
        ):
            raise RuntimeError("apply: target changed before staging")


def _stage(pin: _ParentPin, data: bytes, mode: int) -> str:
    for _ in range(32):
        name = f".bootstrap-{secrets.token_hex(12)}"
        try:
            descriptor = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=pin.descriptor,
            )
        except FileExistsError:
            continue
        try:
            with os.fdopen(descriptor, "wb", closefd=False) as handle:
                handle.write(data)
                handle.flush()
                os.fchmod(handle.fileno(), mode)
                os.fsync(handle.fileno())
        except Exception:
            _unlink(pin, name)
            raise
        finally:
            os.close(descriptor)
        return name
    raise RuntimeError("apply: unable to allocate staging file")


def _reserve(pin: _ParentPin, prefix: str) -> str:
    for _ in range(32):
        name = f"{prefix}{secrets.token_hex(12)}"
        try:
            descriptor = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=pin.descriptor,
            )
        except FileExistsError:
            continue
        os.close(descriptor)
        return name
    raise RuntimeError("apply: unable to allocate backup file")


def _replace_one(
    root: Path,
    pin: _ParentPin,
    relative: str,
    staged_name: str,
    replace: Replace,
) -> None:
    if replace is _ORIGINAL_REPLACE:
        os.replace(
            staged_name,
            _basename(relative),
            src_dir_fd=pin.descriptor,
            dst_dir_fd=pin.descriptor,
        )
        return
    parent = root if pin.relative == "." else root / pin.relative
    replace(parent / staged_name, root / relative)


def _rollback_backups(
    pins: dict[str, _ParentPin],
    backups: dict[str, _Backup],
    originals: dict[str, TrackedFile],
    candidate: dict[str, bytes],
    installed: list[str],
) -> bool:
    success = True
    order = tuple(dict.fromkeys((*backups, *installed)))
    for relative in reversed(order):
        pin = pins[_parent(relative)]
        backup = backups.get(relative)
        recovery = ""
        try:
            target = _basename(relative)
            if _exists(pin, target) and not _matches(
                pin, target, candidate[relative], originals[relative].mode
            ):
                success = False
                continue
            if backup is not None:
                os.replace(
                    backup.name,
                    target,
                    src_dir_fd=pin.descriptor,
                    dst_dir_fd=pin.descriptor,
                )
                backups.pop(relative, None)
                metadata, data = _read(pin, target)
                if (
                    data != backup.data
                    or stat.S_IMODE(metadata.st_mode) != backup.mode
                    or _identity(metadata) != backup.identity
                ):
                    success = False
            else:
                expected = originals[relative]
                recovery = _stage(pin, expected.data, expected.mode)
                os.replace(
                    recovery,
                    target,
                    src_dir_fd=pin.descriptor,
                    dst_dir_fd=pin.descriptor,
                )
                recovery = ""
                if not _matches(pin, target, expected.data, expected.mode):
                    success = False
        except Exception:
            success = False
        finally:
            if recovery and not _unlink(pin, recovery):
                success = False
    return success


def _cleanup_backups(
    pins: dict[str, _ParentPin], backups: dict[str, _Backup]
) -> bool:
    for relative in tuple(backups):
        pin = pins[_parent(relative)]
        if not _unlink(pin, backups[relative].name):
            return False
        backups.pop(relative, None)
    return True


def _cleanup_backup_names(
    pins: dict[str, _ParentPin], backups: dict[str, _Backup]
) -> bool:
    success = True
    for relative, backup in tuple(backups.items()):
        if _unlink(pins[_parent(relative)], backup.name):
            backups.pop(relative, None)
        else:
            success = False
    return success


def _cleanup(pins: dict[str, _ParentPin], staged: dict[str, str]) -> bool:
    success = True
    for relative, name in tuple(staged.items()):
        pin = pins.get(_parent(relative))
        try:
            removed = pin is not None and _unlink(pin, name)
        except Exception:
            removed = False
        if not removed:
            success = False
        else:
            staged.pop(relative, None)
    return success


def _read(pin: _ParentPin, name: str) -> tuple[os.stat_result, bytes]:
    descriptor = os.open(
        name,
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        dir_fd=pin.descriptor,
    )
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise RuntimeError("apply: regular target required")
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            data = handle.read()
        return metadata, data
    finally:
        os.close(descriptor)


def _matches(pin: _ParentPin, name: str, data: bytes, mode: int) -> bool:
    try:
        metadata, current = _read(pin, name)
    except (OSError, RuntimeError):
        return False
    return current == data and stat.S_IMODE(metadata.st_mode) == mode


def _exists(pin: _ParentPin, name: str) -> bool:
    try:
        os.stat(name, dir_fd=pin.descriptor, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _identity(metadata: os.stat_result) -> tuple[int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_size,
        metadata.st_mtime_ns,
    )


def _unlink(pin: _ParentPin, name: str) -> bool:
    try:
        os.unlink(name, dir_fd=pin.descriptor)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _sync_pins(pins: dict[str, _ParentPin]) -> None:
    for relative in sorted(pins):
        os.fsync(pins[relative].descriptor)


def _all_paths_match(
    root_descriptor: int,
    guard: RootGuard,
    pins: dict[str, _ParentPin],
) -> bool:
    return guard.stable() and all(
        pin.path_matches(root_descriptor) for pin in pins.values()
    )


def _parent(relative: str) -> str:
    parent = PurePosixPath(relative).parent.as_posix()
    return parent if parent else "."


def _basename(relative: str) -> str:
    return PurePosixPath(relative).name


def _supports_pinned_directories() -> bool:
    return (
        os.name != "nt"
        and os.open in os.supports_dir_fd
        and os.unlink in os.supports_dir_fd
        and os.rename in os.supports_dir_fd
    )
