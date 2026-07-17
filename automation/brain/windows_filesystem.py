"""Windows handle-pinned worktree traversal, import-safe on other platforms."""

from __future__ import annotations

import ntpath
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from automation.brain.python_cache import is_genuine_python_cache
from automation.brain.records import Payload


FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_READONLY = 0x00000001
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400


@dataclass(frozen=True)
class HandleInfo:
    identity: tuple[int, int | bytes]
    attributes: int
    reparse_tag: int
    size: int
    modified: float
    change_token: int = 0
    stat_device: int | None = None
    stat_inode: int | None = None
    mtime_ticks: int | None = None

    @property
    def st_mode(self) -> int:
        return stat.S_IFDIR if self.is_directory else stat.S_IFREG

    @property
    def st_mtime(self) -> float | int:
        if self.mtime_ticks is not None:
            return self.mtime_ticks // 10_000_000 - 11_644_473_600
        return self.modified

    @property
    def st_dev(self) -> int:
        return self.identity[0] if self.stat_device is None else self.stat_device

    @property
    def st_ino(self) -> int:
        if self.stat_inode is not None:
            return self.stat_inode
        file_id = self.identity[1]
        return (
            int.from_bytes(file_id, "little")
            if isinstance(file_id, bytes)
            else file_id
        )

    @property
    def is_directory(self) -> bool:
        return bool(self.attributes & FILE_ATTRIBUTE_DIRECTORY)

    @property
    def is_reparse(self) -> bool:
        return bool(self.attributes & FILE_ATTRIBUTE_REPARSE_POINT or self.reparse_tag)


@dataclass(frozen=True)
class _Snapshot:
    name: str
    info: HandleInfo
    final_path: str


def iter_windows_worktree_payloads(root: Path, backend=None) -> Iterator[Payload]:
    if backend is None:
        if os.name != "nt":
            yield Payload(".", "worktree", b"", "unsafe-traversal")
            return
        try:
            backend = _CtypesBackend()
        except (AttributeError, OSError):
            yield Payload(".", "worktree", b"", "unsafe-traversal")
            return

    if os.name == "nt":
        logical_root: Path | None = Path(os.path.abspath(root))
        root_path = os.fspath(logical_root)
    else:
        logical_root = None
        root_path = os.fspath(root)
    root_path = root_path.replace("/", "\\")
    root_handle = backend.open(root_path, read=False, pin_directory=True)
    if root_handle is None:
        yield Payload(".", "worktree", b"", "unreadable")
        return
    payloads: list[Payload] = []
    regular_files: dict[str, tuple[bytes, HandleInfo]] = {}
    try:
        root_info = backend.info(root_handle)
        root_final = backend.final_path(root_handle)
        if root_info.is_reparse:
            yield Payload(".", "worktree", b"", "symlink")
            return
        if not root_info.is_directory:
            yield Payload(".", "worktree", b"", "non-regular")
            return
        _walk(
            backend,
            root_path,
            root_handle,
            root_info,
            root_final,
            root_final,
            (),
            payloads,
            regular_files,
        )
    except (OSError, ValueError):
        yield Payload(".", "worktree", b"", "unsafe-traversal")
        return
    finally:
        backend.close(root_handle)

    cache_root = Path(_strip_device_prefix(root_final))
    for payload in sorted(payloads, key=lambda item: os.fsencode(item.path)):
        if payload.mode == "file" and is_genuine_python_cache(
            cache_root,
            payload.path,
            payload.data,
            regular_files.get,
            logical_root=logical_root,
        ):
            payload = Payload(payload.path, payload.source, payload.data, "generated-python-cache")
        yield payload


def _walk(
    backend,
    directory_path: str,
    directory_handle,
    directory_info: HandleInfo,
    directory_final: str,
    root_final: str,
    parents: tuple[str, ...],
    payloads: list[Payload],
    regular_files: dict[str, tuple[bytes, HandleInfo]],
) -> None:
    pending: list[Payload] = []
    snapshots: list[_Snapshot] = []
    try:
        names = backend.names_in(directory_path)
    except OSError:
        _append(pending, parents, b"", "unreadable")
        payloads.extend(pending)
        return

    for name in sorted(names, key=lambda value: (value.casefold(), value)):
        if not _valid_child_name(name):
            _append(pending, (*parents, name), b"", "unsafe-traversal")
            continue
        if not parents and name.casefold() in {".git", ".worktrees"}:
            continue
        child_path = ntpath.join(directory_path, name)
        handle = backend.open(child_path, read=False)
        if handle is None:
            _append(pending, (*parents, name), b"", "unreadable")
            continue
        try:
            info = backend.info(handle)
            final_path = backend.final_path(handle)
        except (OSError, ValueError):
            _append(pending, (*parents, name), b"", "unreadable")
        else:
            if info.is_reparse:
                _append(pending, (*parents, name), b"", "symlink")
            elif not _path_within_root(final_path, root_final):
                _append(pending, (*parents, name), b"", "unsafe-traversal")
            else:
                snapshots.append(_Snapshot(name, info, final_path))
        finally:
            backend.close(handle)

    if not _directory_mapping_is_stable(
        backend,
        directory_path,
        directory_handle,
        directory_info,
        directory_final,
    ):
        _append(payloads, parents, b"", "unsafe-traversal")
        return
    payloads.extend(pending)

    for snapshot in snapshots:
        parts = (*parents, snapshot.name)
        child_path = ntpath.join(directory_path, snapshot.name)
        handle = backend.open(
            child_path,
            read=not snapshot.info.is_directory,
            pin_directory=snapshot.info.is_directory,
        )
        if handle is None:
            _append(payloads, parts, b"", "unreadable")
            continue
        try:
            opened = backend.info(handle)
            final_path = backend.final_path(handle)
            if (
                not _same_snapshot(opened, final_path, snapshot.info, snapshot.final_path)
                or opened.is_reparse
                or not _path_within_root(final_path, root_final)
            ):
                _append(payloads, parts, b"", "unsafe-traversal")
            elif opened.is_directory:
                _walk(
                    backend,
                    child_path,
                    handle,
                    opened,
                    final_path,
                    root_final,
                    parts,
                    payloads,
                    regular_files,
                )
            else:
                data = backend.read(handle, opened)
                after = backend.info(handle)
                if after != opened:
                    _append(payloads, parts, b"", "unsafe-traversal")
                else:
                    relative = "/".join(parts)
                    regular_files[relative] = (data, opened)
                    _append(payloads, parts, data, "file")
        except (OSError, ValueError):
            _append(payloads, parts, b"", "unreadable")
        finally:
            backend.close(handle)


def _directory_mapping_is_stable(
    backend,
    path: str,
    pinned_handle,
    expected: HandleInfo,
    expected_final: str,
) -> bool:
    try:
        if backend.info(pinned_handle) != expected:
            return False
        verification = backend.open(path, read=False, pin_directory=True)
        if verification is None:
            return False
        try:
            current = backend.info(verification)
            final_path = backend.final_path(verification)
            return (
                current.is_directory
                and not current.is_reparse
                and _same_snapshot(current, final_path, expected, expected_final)
            )
        finally:
            backend.close(verification)
    except (OSError, ValueError):
        return False


def _same_snapshot(
    actual: HandleInfo,
    actual_path: str,
    expected: HandleInfo,
    expected_path: str,
) -> bool:
    return actual == expected and _normalize_final_path(actual_path) == _normalize_final_path(
        expected_path
    )


def _path_within_root(candidate: str, root: str) -> bool:
    candidate_normal = _normalize_final_path(candidate)
    root_normal = _normalize_final_path(root)
    try:
        return ntpath.commonpath((candidate_normal, root_normal)) == root_normal
    except ValueError:
        return False


def _normalize_final_path(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(_strip_device_prefix(path)))


def _strip_device_prefix(path: str) -> str:
    lowered = path.casefold()
    if lowered.startswith("\\\\?\\unc\\"):
        return "\\\\" + path[8:]
    if lowered.startswith("\\??\\unc\\"):
        return "\\\\" + path[8:]
    if lowered.startswith("\\\\?\\"):
        return path[4:]
    if lowered.startswith("\\??\\"):
        return path[4:]
    return path


def _valid_child_name(name: str) -> bool:
    return bool(name) and name not in {".", ".."} and not any(
        separator in name for separator in ("/", "\\")
    )


def _append(payloads: list[Payload], parts: tuple[str, ...], data: bytes, mode: str) -> None:
    payloads.append(Payload("/".join(parts) if parts else ".", "worktree", data, mode))


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _GENERIC_READ = 0x80000000
    _FILE_READ_ATTRIBUTES = 0x00000080
    _FILE_SHARE_READ_WRITE = 0x00000001 | 0x00000002
    _FILE_SHARE_DELETE = 0x00000004
    _OPEN_EXISTING = 3
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    _FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
    _FILE_ID_INFO_CLASS = 18
    _FILE_TYPE_DISK = 1
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _FILETIME(ctypes.Structure):
        _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("attributes", wintypes.DWORD),
            ("creation", _FILETIME),
            ("access", _FILETIME),
            ("write", _FILETIME),
            ("volume", wintypes.DWORD),
            ("size_high", wintypes.DWORD),
            ("size_low", wintypes.DWORD),
            ("links", wintypes.DWORD),
            ("index_high", wintypes.DWORD),
            ("index_low", wintypes.DWORD),
        ]

    class _FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    class _FILE_ID_128(ctypes.Structure):
        _fields_ = [("identifier", ctypes.c_ubyte * 16)]

    class _FILE_ID_INFO(ctypes.Structure):
        _fields_ = [("volume", ctypes.c_ulonglong), ("file_id", _FILE_ID_128)]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION),
    ]
    _kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
    _kernel32.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ]
    _kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    _kernel32.GetFinalPathNameByHandleW.argtypes = [
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
    ]
    _kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    _kernel32.GetFileType.argtypes = [wintypes.HANDLE]
    _kernel32.GetFileType.restype = wintypes.DWORD
    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    class _CtypesBackend:
        def open(self, path: str, *, read: bool, pin_directory: bool = False):
            access = _FILE_READ_ATTRIBUTES | (_GENERIC_READ if read else 0)
            flags = _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS
            sharing = _FILE_SHARE_READ_WRITE
            if not pin_directory:
                sharing |= _FILE_SHARE_DELETE
            handle = _kernel32.CreateFileW(
                _extended_path(path), access, sharing, None,
                _OPEN_EXISTING, flags, None,
            )
            if handle == _INVALID_HANDLE_VALUE or handle is None:
                return None
            if _kernel32.GetFileType(handle) != _FILE_TYPE_DISK:
                self.close(handle)
                return None
            return handle

        def info(self, handle) -> HandleInfo:
            basic = _BY_HANDLE_FILE_INFORMATION()
            tagged = _FILE_ATTRIBUTE_TAG_INFO()
            identifier = _FILE_ID_INFO()
            if not _kernel32.GetFileInformationByHandle(handle, ctypes.byref(basic)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not _kernel32.GetFileInformationByHandleEx(
                handle, _FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(tagged), ctypes.sizeof(tagged)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            if not _kernel32.GetFileInformationByHandleEx(
                handle, _FILE_ID_INFO_CLASS, ctypes.byref(identifier), ctypes.sizeof(identifier)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            size = basic.size_low | basic.size_high << 32
            ticks = basic.write.low | basic.write.high << 32
            modified = ticks / 10_000_000 - 11_644_473_600
            identity = (identifier.volume, bytes(identifier.file_id.identifier))
            stat_inode = basic.index_low | basic.index_high << 32
            return HandleInfo(
                identity,
                tagged.attributes,
                tagged.tag,
                size,
                modified,
                ticks,
                basic.volume,
                stat_inode,
                ticks,
            )

        def final_path(self, handle) -> str:
            required = _kernel32.GetFinalPathNameByHandleW(handle, None, 0, 0)
            if not required:
                raise ctypes.WinError(ctypes.get_last_error())
            buffer = ctypes.create_unicode_buffer(required + 1)
            written = _kernel32.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
            if not written or written >= len(buffer):
                raise ctypes.WinError(ctypes.get_last_error())
            return buffer.value

        def names_in(self, path: str) -> list[str]:
            with os.scandir(_extended_path(path)) as entries:
                return [entry.name for entry in entries]

        def read(self, handle, expected: HandleInfo) -> bytes:
            chunks: list[bytes] = []
            buffer = ctypes.create_string_buffer(1024 * 1024)
            while True:
                count = wintypes.DWORD()
                if not _kernel32.ReadFile(
                    handle, buffer, len(buffer), ctypes.byref(count), None
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not count.value:
                    break
                chunks.append(buffer.raw[: count.value])
            if self.info(handle) != expected:
                raise OSError("file changed during verified read")
            return b"".join(chunks)

        def close(self, handle) -> None:
            if handle is not None and handle != _INVALID_HANDLE_VALUE:
                _kernel32.CloseHandle(handle)


def _extended_path(path: str | os.PathLike[str]) -> str:
    path = os.fspath(path)
    if path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + ntpath.abspath(path)
