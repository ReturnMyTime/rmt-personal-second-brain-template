"""Bounded enumeration of raw reachable Git commit and tag metadata."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Iterator

from automation.brain.git_snapshot import EnumerationError
from automation.brain.records import Payload


MAX_REACHABLE_OBJECTS = 100_000
MAX_ENUMERATION_BYTES = 6_500_000
MAX_METADATA_OBJECTS = 20_000
MAX_METADATA_OBJECT_BYTES = 1024 * 1024
MAX_METADATA_TOTAL_BYTES = 32 * 1024 * 1024
_OBJECT_KINDS = frozenset({"blob", "commit", "tag", "tree"})


def iter_reachable_metadata_payloads(root: Path) -> Iterator[Payload]:
    """Yield each reachable commit or annotated-tag object exactly once."""
    root = Path(root)
    object_ids = _reachable_object_ids(root)
    object_info = _object_info(root, object_ids)
    metadata = {
        object_id: info
        for object_id, info in object_info.items()
        if info[0] in {"commit", "tag"}
    }
    if len(metadata) > MAX_METADATA_OBJECTS:
        raise EnumerationError("history-metadata")
    if any(size > MAX_METADATA_OBJECT_BYTES for _, size in metadata.values()):
        raise EnumerationError("history-metadata")
    total_size = sum(size for _, size in metadata.values())
    if total_size > MAX_METADATA_TOTAL_BYTES:
        raise EnumerationError("history-metadata")
    objects = _read_metadata_objects(root, metadata, total_size)
    for object_id in sorted(metadata):
        kind, _ = metadata[object_id]
        raw = objects[object_id]
        if kind == "commit":
            _validate_commit(raw, object_info)
        else:
            _validate_tag(raw, object_info)
        yield Payload(
            ".",
            "history-metadata:" + object_id,
            raw,
            "100644",
        )


def _reachable_object_ids(root: Path) -> set[str]:
    output = _bounded_git(
        root,
        ["rev-list", "--objects", "--all", "--no-object-names"],
        MAX_ENUMERATION_BYTES,
    )
    lines = output.splitlines()
    if (
        not lines
        or len(lines) > MAX_REACHABLE_OBJECTS
        or len(lines) != len(set(lines))
    ):
        raise EnumerationError("history-metadata")
    try:
        object_ids = {line.decode("ascii", "strict") for line in lines}
    except UnicodeError as error:
        raise EnumerationError("history-metadata") from error
    if any(not _valid_oid(object_id) for object_id in object_ids):
        raise EnumerationError("history-metadata")
    return object_ids


def _object_info(root: Path, object_ids: set[str]) -> dict[str, tuple[str, int]]:
    ordered = sorted(object_ids)
    output = _batch_git(
        root,
        ["cat-file", "--batch-check"],
        "".join(f"{object_id}\n" for object_id in ordered).encode("ascii"),
        MAX_ENUMERATION_BYTES * 2,
    )
    lines = output.splitlines()
    if len(lines) != len(ordered):
        raise EnumerationError("history-metadata")
    result: dict[str, tuple[str, int]] = {}
    for expected, line in zip(ordered, lines, strict=True):
        fields = line.split()
        if len(fields) != 3 or fields[0] != expected.encode("ascii"):
            raise EnumerationError("history-metadata")
        try:
            kind = fields[1].decode("ascii", "strict")
            size = int(fields[2])
        except (UnicodeError, ValueError) as error:
            raise EnumerationError("history-metadata") from error
        if kind not in _OBJECT_KINDS or size < 0:
            raise EnumerationError("history-metadata")
        result[expected] = kind, size
    return result


def _read_metadata_objects(
    root: Path,
    metadata: dict[str, tuple[str, int]],
    total_size: int,
) -> dict[str, bytes]:
    ordered = sorted(metadata)
    header_budget = len(ordered) * 160 + 1
    output = _batch_git(
        root,
        ["cat-file", "--batch"],
        "".join(f"{object_id}\n" for object_id in ordered).encode("ascii"),
        total_size + header_budget,
    )
    cursor = 0
    result: dict[str, bytes] = {}
    for expected in ordered:
        line_end = output.find(b"\n", cursor)
        if line_end < 0:
            raise EnumerationError("history-metadata")
        fields = output[cursor:line_end].split()
        expected_kind, expected_size = metadata[expected]
        if (
            len(fields) != 3
            or fields[0] != expected.encode("ascii")
            or fields[1] != expected_kind.encode("ascii")
        ):
            raise EnumerationError("history-metadata")
        try:
            reported_size = int(fields[2])
        except ValueError as error:
            raise EnumerationError("history-metadata") from error
        if reported_size != expected_size:
            raise EnumerationError("history-metadata")
        start = line_end + 1
        end = start + expected_size
        if end >= len(output) or output[end : end + 1] != b"\n":
            raise EnumerationError("history-metadata")
        result[expected] = output[start:end]
        cursor = end + 1
    if cursor != len(output):
        raise EnumerationError("history-metadata")
    return result


def _validate_commit(raw: bytes, object_info: dict[str, tuple[str, int]]) -> None:
    headers = _headers(raw)
    names = [name for name, _ in headers]
    if (
        not names
        or names[0] != b"tree"
        or names.count(b"tree") != 1
        or names.count(b"author") != 1
        or names.count(b"committer") != 1
        or names.index(b"author") > names.index(b"committer")
    ):
        raise EnumerationError("history-metadata")
    for name, value in headers:
        if name == b"tree":
            _require_target(value, "tree", object_info)
        elif name == b"parent":
            _require_target(value, "commit", object_info)
        elif name in {b"author", b"committer"} and not value:
            raise EnumerationError("history-metadata")


def _validate_tag(raw: bytes, object_info: dict[str, tuple[str, int]]) -> None:
    headers = _headers(raw)
    names = [name for name, _ in headers]
    required = [b"object", b"type", b"tag", b"tagger"]
    if names[:4] != required or any(names.count(name) != 1 for name in required):
        raise EnumerationError("history-metadata")
    values = dict(headers)
    try:
        target_kind = values[b"type"].decode("ascii", "strict")
    except UnicodeError as error:
        raise EnumerationError("history-metadata") from error
    if target_kind not in _OBJECT_KINDS or not values[b"tag"] or not values[b"tagger"]:
        raise EnumerationError("history-metadata")
    _require_target(values[b"object"], target_kind, object_info)


def _headers(raw: bytes) -> list[tuple[bytes, bytes]]:
    header, separator, _ = raw.partition(b"\n\n")
    if not separator or not header or b"\0" in raw:
        raise EnumerationError("history-metadata")
    result: list[tuple[bytes, bytes]] = []
    for line in header.split(b"\n"):
        if line.startswith(b" "):
            if not result:
                raise EnumerationError("history-metadata")
            continue
        name, separator, value = line.partition(b" ")
        if not separator or not name or not value:
            raise EnumerationError("history-metadata")
        result.append((name, value))
    return result


def _require_target(
    raw_object_id: bytes,
    kind: str,
    object_info: dict[str, tuple[str, int]],
) -> None:
    try:
        object_id = raw_object_id.decode("ascii", "strict")
    except UnicodeError as error:
        raise EnumerationError("history-metadata") from error
    if not _valid_oid(object_id) or object_info.get(object_id, (None,))[0] != kind:
        raise EnumerationError("history-metadata")


def _bounded_git(root: Path, arguments: list[str], limit: int) -> bytes:
    try:
        process = subprocess.Popen(
            ["git", "--no-replace-objects", "-C", os.fspath(root), *arguments],
            env=_sanitized_environment(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        raise EnumerationError("history-metadata") from error
    assert process.stdout is not None
    try:
        output = process.stdout.read(limit + 1)
    finally:
        process.stdout.close()
    if len(output) > limit:
        process.kill()
        process.wait()
        raise EnumerationError("history-metadata")
    if process.wait() != 0:
        raise EnumerationError("history-metadata")
    return output


def _batch_git(root: Path, arguments: list[str], data: bytes, limit: int) -> bytes:
    try:
        process = subprocess.run(
            ["git", "--no-replace-objects", "-C", os.fspath(root), *arguments],
            env=_sanitized_environment(root),
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as error:
        raise EnumerationError("history-metadata") from error
    if process.returncode or len(process.stdout) > limit:
        raise EnumerationError("history-metadata")
    return process.stdout


def _sanitized_environment(root: Path) -> dict[str, str]:
    keep = {"PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR"}
    environment = {key: value for key, value in os.environ.items() if key in keep}
    empty_home = root.absolute() / ".git-sanitized-home"
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "HOME": os.fspath(empty_home),
            "XDG_CONFIG_HOME": os.fspath(empty_home),
        }
    )
    return environment


def _valid_oid(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value))
