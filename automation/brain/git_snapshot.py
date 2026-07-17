"""Sanitized, replacement-free Git snapshot enumeration."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Iterator

from automation.brain.records import Finding, Payload


class EnumerationError(RuntimeError):
    def __init__(self, source: str):
        super().__init__(f"unable to enumerate {source}")
        self.source = source


def repository_integrity_findings(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    try:
        top = Path(os.fsdecode(_git(root, ["rev-parse", "--show-toplevel"], "repository").strip()))
        if not _same_location(root.absolute(), top):
            findings.append(Finding("repository-integrity", ".git/root", "repository"))
        git_dir = Path(os.fsdecode(_git(root, ["rev-parse", "--absolute-git-dir"], "repository").strip()))
        common_raw = _git(root, ["rev-parse", "--git-common-dir"], "repository").strip()
        common_dir = Path(os.fsdecode(common_raw))
        if not common_dir.is_absolute():
            common_dir = (root / common_dir).absolute()
        replacements = _git(
            root,
            ["for-each-ref", "--format=%(refname)", "refs/replace"],
            "repository",
        )
        if replacements.strip():
            findings.append(Finding("repository-integrity", ".git/replace", "repository"))
        if _nonempty_any({git_dir / "info/grafts", common_dir / "info/grafts"}):
            findings.append(Finding("repository-integrity", ".git/grafts", "repository"))
        shallow = _git(root, ["rev-parse", "--is-shallow-repository"], "repository").strip()
        if shallow == b"true" or _nonempty_any({git_dir / "shallow", common_dir / "shallow"}):
            findings.append(Finding("repository-integrity", ".git/shallow", "repository"))
        object_path = Path(
            os.fsdecode(_git(root, ["rev-parse", "--git-path", "objects"], "repository").strip())
        )
        if not object_path.is_absolute():
            object_path = (root / object_path).absolute()
        if _nonempty_any({object_path / "info/alternates", common_dir / "objects/info/alternates"}):
            findings.append(Finding("repository-integrity", ".git/alternates", "repository"))
    except (EnumerationError, OSError, UnicodeError):
        findings.append(Finding("repository-integrity", ".git/state", "repository"))
    return sorted(set(findings), key=lambda item: (item.path, item.category))


def iter_index_payloads(root: Path) -> Iterator[Payload]:
    output = _git(root, ["ls-files", "--stage", "-z"], "index")
    records: list[tuple[bytes, str, str]] = []
    for raw in output.split(b"\0"):
        if not raw:
            continue
        header, separator, raw_path = raw.partition(b"\t")
        fields = header.split()
        if not separator or len(fields) != 3:
            raise EnumerationError("index")
        try:
            mode = fields[0].decode("ascii", "strict")
            object_id = fields[1].decode("ascii", "strict")
        except UnicodeError as error:
            raise EnumerationError("index") from error
        if not _valid_oid(object_id):
            raise EnumerationError("index")
        records.append((raw_path, mode, object_id))
    blobs = _blobs(
        root,
        {object_id for _, mode, object_id in records if mode in {"100644", "100755", "120000"}},
        "index",
    )
    for raw_path, mode, object_id in sorted(records, key=lambda item: item[0]):
        data = blobs[object_id] if mode in {"100644", "100755", "120000"} else b""
        yield Payload(os.fsdecode(raw_path), "index", data, mode)


def iter_history_payloads(root: Path) -> Iterator[Payload]:
    commits = _original_commits(root)
    records: list[tuple[bytes, bytes, str, str]] = []
    for commit in commits:
        raw_commit = commit.encode("ascii")
        tree = _git(root, ["ls-tree", "-rz", "--full-tree", commit], "history")
        for raw in tree.split(b"\0"):
            if not raw:
                continue
            header, separator, raw_path = raw.partition(b"\t")
            fields = header.split()
            if not separator or len(fields) != 3:
                raise EnumerationError("history")
            try:
                mode = fields[0].decode("ascii", "strict")
                object_id = fields[2].decode("ascii", "strict")
            except UnicodeError as error:
                raise EnumerationError("history") from error
            if not _valid_oid(object_id):
                raise EnumerationError("history")
            records.append((raw_path, raw_commit, mode, object_id))
    blobs = _blobs(
        root,
        {object_id for _, _, mode, object_id in records if mode in {"100644", "100755", "120000"}},
        "history",
    )
    for raw_path, commit, mode, object_id in sorted(records, key=lambda item: (item[0], item[1])):
        data = blobs[object_id] if mode in {"100644", "100755", "120000"} else b""
        yield Payload(os.fsdecode(raw_path), "history:" + commit.decode("ascii"), data, mode)


def iter_reachable_blob_payloads(root: Path) -> Iterator[Payload]:
    """Yield every blob and tree-entry path reachable from HEAD or any ref."""
    output = _git(
        root,
        ["rev-list", "--objects", "--all", "--no-object-names"],
        "history",
    )
    try:
        object_ids = {
            line.decode("ascii", "strict")
            for line in output.splitlines()
            if line
        }
    except UnicodeError as error:
        raise EnumerationError("history") from error
    if any(not _valid_oid(object_id) for object_id in object_ids):
        raise EnumerationError("history")
    types = _object_types(root, object_ids, "history")
    blob_ids = {object_id for object_id, kind in types.items() if kind == "blob"}
    blobs = _blobs(root, blob_ids, "history")
    records: list[tuple[bytes, str, str, str]] = []
    for tree_id in sorted(object_id for object_id, kind in types.items() if kind == "tree"):
        tree = _git(root, ["ls-tree", "-rz", "--full-tree", tree_id], "history")
        for raw in tree.split(b"\0"):
            if not raw:
                continue
            header, separator, raw_path = raw.partition(b"\t")
            fields = header.split()
            if not separator or not raw_path or len(fields) != 3:
                raise EnumerationError("history")
            try:
                mode = fields[0].decode("ascii", "strict")
                kind = fields[1].decode("ascii", "strict")
                object_id = fields[2].decode("ascii", "strict")
            except UnicodeError as error:
                raise EnumerationError("history") from error
            if (
                not _valid_oid(object_id)
                or types.get(object_id) != kind
                or kind not in {"blob", "commit"}
                or kind == "commit" and mode != "160000"
                or kind == "blob" and mode == "160000"
            ):
                raise EnumerationError("history")
            records.append((raw_path, tree_id, mode, object_id))

    referenced_blobs: set[str] = set()
    for raw_path, tree_id, mode, object_id in sorted(records):
        path = raw_path.decode("utf-8", "surrogateescape")
        if path.encode("utf-8", "surrogateescape") != raw_path:
            raise EnumerationError("history")
        data = blobs[object_id] if object_id in blobs else b""
        if object_id in blobs:
            referenced_blobs.add(object_id)
        yield Payload(path, "history:" + tree_id, data, mode)
    for object_id in sorted(blob_ids - referenced_blobs):
        yield Payload(".", "history:" + object_id, blobs[object_id], "100644")


def _original_commits(root: Path) -> list[str]:
    """Walk parent headers from raw commit objects, bypassing grafted ancestry."""
    try:
        head = _git(root, ["rev-parse", "--verify", "HEAD"], "history").strip().decode("ascii")
    except UnicodeError as error:
        raise EnumerationError("history") from error
    if not _valid_oid(head):
        raise EnumerationError("history")
    pending = [head]
    seen: set[str] = set()
    while pending:
        commit = pending.pop()
        if commit in seen:
            continue
        raw = _git(root, ["cat-file", "commit", commit], "history")
        parents: list[str] = []
        for line in raw.splitlines():
            if not line:
                break
            if line.startswith(b"parent "):
                try:
                    parents.append(line[7:].decode("ascii", "strict"))
                except UnicodeError as error:
                    raise EnumerationError("history") from error
        if any(not _valid_oid(parent) for parent in parents):
            raise EnumerationError("history")
        seen.add(commit)
        pending.extend(sorted(parents, reverse=True))
    return sorted(seen)


def _blobs(root: Path, object_ids: set[str], source: str) -> dict[str, bytes]:
    ordered = sorted(object_ids)
    try:
        process = subprocess.run(
            [
                "git", "--no-replace-objects", "-C", os.fspath(root),
                "cat-file", "--batch",
            ],
            env=_sanitized_environment(root),
            input="".join(f"{object_id}\n" for object_id in ordered).encode("ascii"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as error:
        raise EnumerationError(source) from error
    if process.returncode:
        raise EnumerationError(source)
    output = process.stdout
    cursor = 0
    result: dict[str, bytes] = {}
    for expected in ordered:
        line_end = output.find(b"\n", cursor)
        if line_end < 0:
            raise EnumerationError(source)
        fields = output[cursor:line_end].split()
        if len(fields) != 3 or fields[0] != expected.encode() or fields[1] != b"blob":
            raise EnumerationError(source)
        try:
            size = int(fields[2])
        except ValueError as error:
            raise EnumerationError(source) from error
        start = line_end + 1
        end = start + size
        if end >= len(output) or output[end:end + 1] != b"\n":
            raise EnumerationError(source)
        result[expected] = output[start:end]
        cursor = end + 1
    if cursor != len(output):
        raise EnumerationError(source)
    return result


def _object_types(root: Path, object_ids: set[str], source: str) -> dict[str, str]:
    ordered = sorted(object_ids)
    try:
        process = subprocess.run(
            [
                "git", "--no-replace-objects", "-C", os.fspath(root),
                "cat-file", "--batch-check",
            ],
            env=_sanitized_environment(root),
            input="".join(f"{object_id}\n" for object_id in ordered).encode("ascii"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as error:
        raise EnumerationError(source) from error
    if process.returncode:
        raise EnumerationError(source)
    lines = process.stdout.splitlines()
    if len(lines) != len(ordered):
        raise EnumerationError(source)
    result: dict[str, str] = {}
    for expected, line in zip(ordered, lines):
        fields = line.split()
        if len(fields) != 3 or fields[0] != expected.encode("ascii"):
            raise EnumerationError(source)
        try:
            kind = fields[1].decode("ascii", "strict")
            int(fields[2])
        except (UnicodeError, ValueError) as error:
            raise EnumerationError(source) from error
        if kind not in {"blob", "commit", "tag", "tree"}:
            raise EnumerationError(source)
        result[expected] = kind
    return result


def _git(root: Path, arguments: list[str], source: str) -> bytes:
    environment = _sanitized_environment(root)
    try:
        process = subprocess.run(
            ["git", "--no-replace-objects", "-C", os.fspath(root), *arguments],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as error:
        raise EnumerationError(source) from error
    if process.returncode:
        raise EnumerationError(source)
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


def _nonempty_any(paths: set[Path]) -> bool:
    for path in paths:
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return True
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 0:
            return True
    return False


def _valid_oid(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value))


def _same_location(left: Path, right: Path) -> bool:
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False
