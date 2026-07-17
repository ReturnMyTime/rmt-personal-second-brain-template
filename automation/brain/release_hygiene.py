"""External-denylist hygiene scan for public release acceptance."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from automation.brain.filesystem import iter_worktree_payloads
from automation.brain.git_metadata import iter_reachable_metadata_payloads
from automation.brain.git_snapshot import (
    EnumerationError,
    iter_index_payloads,
    iter_reachable_blob_payloads,
    repository_integrity_findings,
)


_REGULAR_MODES = frozenset({"file", "100644", "100755"})


class DenylistError(RuntimeError):
    """Stable failure that never includes private denylist content."""


def scan_private_source_markers(root: Path, denylist_path: Path) -> list[str]:
    """Return source labels only; never return marker text or matching paths."""
    terms = _read_external_denylist(denylist_path)
    try:
        denylist_path.resolve(strict=True).relative_to(root.resolve(strict=True))
    except ValueError:
        pass
    except OSError as error:
        raise DenylistError("private-source denylist is unavailable") from error
    else:
        raise DenylistError("private-source denylist must be outside the repository")
    if repository_integrity_findings(root):
        return ["repository-integrity"]

    findings: set[str] = set()
    sources = (
        ("worktree", iter_worktree_payloads(root)),
        ("index", iter_index_payloads(root)),
        ("history", iter_reachable_blob_payloads(root)),
        ("history-metadata", iter_reachable_metadata_payloads(root)),
    )
    for source, payloads in sources:
        try:
            for payload in payloads:
                if payload.mode == "generated-python-cache":
                    continue
                if not _safe_payload_path(payload.path):
                    findings.add(f"{source}:unsafe-entry")
                    continue
                if payload.mode not in _REGULAR_MODES:
                    findings.add(f"{source}:unsafe-entry")
                    continue
                path_bytes = os.fsencode(payload.path)
                if _contains_marker(path_bytes, terms) or _contains_marker(
                    payload.data, terms
                ):
                    findings.add(f"{source}:marker")
        except (EnumerationError, OSError, UnicodeError, subprocess.SubprocessError):
            findings.add(f"{source}:enumeration-error")
    return sorted(findings)


def _read_external_denylist(path: Path) -> tuple[bytes, ...]:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = None
    try:
        expected = path.lstat()
        if stat.S_ISLNK(expected.st_mode) or not stat.S_ISREG(expected.st_mode):
            raise DenylistError("private-source denylist must be a regular file")
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or not os.path.samestat(expected, opened)
            or _denylist_state(expected) != _denylist_state(opened)
        ):
            raise DenylistError("private-source denylist changed while opening")
        if opened.st_size > 1024 * 1024:
            raise DenylistError("private-source denylist exceeds the size limit")
        first = _read_exact(descriptor, opened.st_size)
        os.lseek(descriptor, 0, os.SEEK_SET)
        second = _read_exact(descriptor, opened.st_size)
        final = os.fstat(descriptor)
        final_path = path.lstat()
        if (
            first != second
            or _denylist_state(opened) != _denylist_state(final)
            or _denylist_state(opened) != _denylist_state(final_path)
            or not os.path.samestat(opened, final)
            or not os.path.samestat(opened, final_path)
        ):
            raise DenylistError("private-source denylist changed during read")
        text = first.decode("utf-8", "strict")
    except DenylistError:
        raise
    except (OSError, UnicodeError, ValueError):
        raise DenylistError("private-source denylist is unavailable") from None
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass

    terms = tuple(
        dict.fromkeys(
            line.strip().encode("utf-8") for line in text.splitlines() if line.strip()
        )
    )
    if not terms:
        raise DenylistError("private-source denylist has no markers")
    return terms


def _denylist_state(metadata: os.stat_result) -> tuple[int, int, int, int, int]:
    mtime = getattr(metadata, "st_mtime_ns", int(metadata.st_mtime * 1_000_000_000))
    ctime = getattr(metadata, "st_ctime_ns", int(metadata.st_ctime * 1_000_000_000))
    return metadata.st_dev, metadata.st_ino, metadata.st_size, mtime, ctime


def _read_exact(descriptor: int, expected_size: int) -> bytes:
    chunks = []
    total = 0
    while True:
        chunk = os.read(descriptor, 64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > expected_size:
            raise DenylistError("private-source denylist changed during read")
        chunks.append(chunk)
    if total != expected_size:
        raise DenylistError("private-source denylist changed during read")
    return b"".join(chunks)


def _contains_marker(value: bytes, terms: tuple[bytes, ...]) -> bool:
    folded = value.lower()
    return any(term.lower() in folded for term in terms)


def _safe_payload_path(path: str) -> bool:
    if path == ".":
        return True
    try:
        path.encode("utf-8", "strict")
    except UnicodeError:
        return False
    parts = path.split("/")
    return (
        bool(path)
        and not path.startswith("/")
        and "\\" not in path
        and all(part not in {"", ".", ".."} for part in parts)
        and all(ord(character) >= 32 and ord(character) != 127 for character in path)
    )
