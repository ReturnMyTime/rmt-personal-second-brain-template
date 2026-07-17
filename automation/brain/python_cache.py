"""Strict attestation for generated CPython bytecode caches."""

from __future__ import annotations

import importlib.util
import io
import marshal
import os
import stat
import types
from pathlib import Path
from typing import Callable


ReadSource = Callable[[str], tuple[bytes, os.stat_result] | None]


def is_genuine_python_cache(
    root: Path,
    relative: str,
    data: bytes,
    read_source: ReadSource,
    logical_root: Path | None = None,
) -> bool:
    """Recognize only a current, source-bound PEP 3147 bytecode cache."""
    relative_path = Path(relative)
    if relative_path.parent.name != "__pycache__" or relative_path.suffix != ".pyc":
        return False
    cache_path = root / relative_path
    try:
        source_path = Path(importlib.util.source_from_cache(os.fspath(cache_path)))
        source_path.relative_to(root)
    except (NotImplementedError, ValueError):
        return False

    try:
        candidates = {
            Path(importlib.util.cache_from_source(os.fspath(source_path), optimization="")): 0,
            Path(importlib.util.cache_from_source(os.fspath(source_path), optimization="1")): 1,
            Path(importlib.util.cache_from_source(os.fspath(source_path), optimization="2")): 2,
        }
    except (NotImplementedError, ValueError):
        return False
    optimization = candidates.get(cache_path)
    if optimization is None:
        return False
    relative_source = source_path.relative_to(root).as_posix()
    source = read_source(relative_source)
    if source is None:
        return False
    source_data, source_metadata = source
    if not stat.S_ISREG(source_metadata.st_mode):
        return False
    if len(data) < 16:
        return False
    if data[:4] != importlib.util.MAGIC_NUMBER:
        return False

    flags = int.from_bytes(data[4:8], "little")
    if flags not in {0, 1, 3}:
        return False
    if flags & 1:
        if data[8:16] != importlib.util.source_hash(source_data):
            return False
    else:
        cached_mtime = int.from_bytes(data[8:12], "little")
        cached_size = int.from_bytes(data[12:16], "little")
        if cached_mtime != int(source_metadata.st_mtime) & 0xFFFFFFFF:
            return False
        if cached_size != len(source_data) & 0xFFFFFFFF:
            return False

    stream = io.BytesIO(data[16:])
    try:
        code = marshal.load(stream)
    except Exception:
        return False
    if not isinstance(code, types.CodeType) or stream.read(1) != b"":
        return False
    relative_source_path = Path(relative_source)
    filenames = {
        os.fspath(source_path),
        os.fspath(relative_source_path),
        relative_source_path.as_posix(),
    }
    if (
        not relative_source_path.is_absolute()
        and relative_source_path.parts
        and all(part not in {"", ".", ".."} for part in relative_source_path.parts)
    ):
        filenames.add("./" + relative_source_path.as_posix())
        filenames.add("." + os.sep + os.fspath(relative_source_path))
    logical_filename = _logical_source_filename(
        root,
        logical_root,
        relative_source_path,
        source_path,
        source_metadata,
    )
    if logical_filename is not None:
        filenames.add(logical_filename)
    attested_filename = _attested_source_filename(
        code.co_filename,
        root,
        logical_root,
        relative_source_path,
        source_path,
        source_metadata,
    )
    if attested_filename is not None:
        filenames.add(attested_filename)
    for filename in filenames:
        try:
            expected = compile(
                source_data,
                filename,
                "exec",
                dont_inherit=True,
                optimize=optimization,
            )
        except Exception:
            return False
        if _same_code_metadata(code, expected):
            return True
    return False


def _logical_source_filename(
    canonical_root: Path,
    logical_root: Path | None,
    relative_source: Path,
    canonical_source: Path,
    pinned_source_metadata: os.stat_result,
) -> str | None:
    """Return one proven alias filename without reading source through the alias."""
    if (
        logical_root is None
        or relative_source.is_absolute()
        or not relative_source.parts
        or any(part in {"", ".", ".."} for part in relative_source.parts)
    ):
        return None
    logical_root = logical_root.absolute()
    logical_source = logical_root.joinpath(*relative_source.parts)
    return _attested_source_filename(
        os.fspath(logical_source),
        canonical_root,
        logical_root,
        relative_source,
        canonical_source,
        pinned_source_metadata,
    )


def _attested_source_filename(
    filename: str,
    canonical_root: Path,
    logical_root: Path | None,
    relative_source: Path,
    canonical_source: Path,
    pinned_source_metadata: os.stat_result,
) -> str | None:
    """Accept an exact code filename only beneath a proven repository root."""
    if (
        not filename
        or any(ord(character) < 32 or ord(character) == 127 for character in filename)
        or relative_source.is_absolute()
        or not relative_source.parts
        or any(part in {"", ".", ".."} for part in relative_source.parts)
    ):
        return None
    candidate = Path(filename)
    if not candidate.is_absolute():
        return None
    try:
        resolved_canonical_root = canonical_root.resolve(strict=True)
        resolved_canonical_source = canonical_source.resolve(strict=True)
        resolved_canonical_source.relative_to(resolved_canonical_root)
    except (OSError, RuntimeError, ValueError):
        return None
    for approved_root in (canonical_root, logical_root):
        if approved_root is None:
            continue
        try:
            approved_root = approved_root.absolute()
            if candidate.relative_to(approved_root) != relative_source:
                continue
            resolved_approved_root = approved_root.resolve(strict=True)
            if not os.path.samefile(resolved_approved_root, resolved_canonical_root):
                continue
            resolved_candidate = candidate.resolve(strict=True)
            resolved_candidate.relative_to(resolved_approved_root)
            if not os.path.samefile(resolved_candidate, resolved_canonical_source):
                continue
            if not os.path.samestat(candidate.stat(), pinned_source_metadata):
                continue
            return filename
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def _same_code_metadata(actual: types.CodeType, expected: types.CodeType) -> bool:
    fields = (
        "co_argcount", "co_posonlyargcount", "co_kwonlyargcount", "co_nlocals",
        "co_stacksize", "co_flags", "co_code", "co_names", "co_varnames",
        "co_filename", "co_name", "co_qualname", "co_firstlineno", "co_linetable",
        "co_exceptiontable", "co_freevars", "co_cellvars",
    )
    if any(getattr(actual, field) != getattr(expected, field) for field in fields):
        return False
    if len(actual.co_consts) != len(expected.co_consts):
        return False
    return all(
        _same_constant_metadata(left, right)
        for left, right in zip(actual.co_consts, expected.co_consts)
    )


def _same_constant_metadata(left: object, right: object) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, types.CodeType) and isinstance(right, types.CodeType):
        return _same_code_metadata(left, right)
    if isinstance(left, tuple) and isinstance(right, tuple):
        return len(left) == len(right) and all(
            _same_constant_metadata(a, b) for a, b in zip(left, right)
        )
    return left == right
