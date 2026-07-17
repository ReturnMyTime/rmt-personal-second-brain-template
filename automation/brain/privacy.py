"""Fail-closed private-data scanning across Git and filesystem snapshots."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Iterable

from automation.brain.filesystem import iter_worktree_payloads
from automation.brain.git_snapshot import (
    EnumerationError,
    iter_history_payloads,
    iter_index_payloads,
    repository_integrity_findings,
)
from automation.brain.records import Finding, Payload


_EMAIL = re.compile(
    r"(?<![A-Za-z0-9.!#$%&'*+/=?^_`{|}~-])"
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
_CREDENTIAL = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9]{32,}|github_pat_[A-Za-z0-9_]{22,}|"
    r"glpat-[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}|"
    r"AIza[A-Za-z0-9_-]{30,}|xox[baprs]-[A-Za-z0-9-]{20,}|"
    r"(?:sk|rk)-(?:proj-)?[A-Za-z0-9_-]{20,}|"
    r"Bearer\s+[A-Za-z0-9._~+/-]{16,}|"
    r"(?:api[_-]?key|access[_-]?token|auth[_-]?token)"
    r"\s*[:=]\s*['\"]?[A-Za-z0-9_./+~-]{12,})",
    re.IGNORECASE,
)
_PRIVATE_KEY = re.compile(
    r"-{5}BEGIN\s+(?:(?:(?:RSA|DSA|EC|OPENSSH|ENCRYPTED)\s+)?"
    r"PRIVATE\s+KEY|PGP\s+PRIVATE\s+KEY\s+BLOCK)-{5}",
    re.IGNORECASE,
)
_GOVERNMENT_ID = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_ROUTING_ACCOUNT = re.compile(
    r"\b(?:routing(?:[_ -]?number)?|account(?:[_ -]?number)?)"
    r"\s*[:=]\s*['\"]?\d{6,17}\b",
    re.IGNORECASE,
)
_CERTIFICATE = re.compile(r"-{5}BEGIN\s+CERTIFICATE-{5}", re.IGNORECASE)
_SECRET_ASSIGNMENT = re.compile(
    r"(?im)^(?:[a-z][a-z0-9_]*_)?"
    r"(?:client_secret|secret|password|token|private_key)"
    r"(?:_[a-z0-9]+)*\s*[:=]\s*[^\s#][^\r\n]*$"
)
_PROHIBITED_SUFFIXES = frozenset(
    {
        ".accdb", ".bin", ".cer", ".crt", ".db", ".der", ".dll",
        ".dylib", ".exe", ".jks", ".key", ".keystore", ".mdb",
        ".p12", ".pem", ".pfx", ".pyc", ".pyd", ".pyo", ".so",
        ".sqlite", ".sqlite3",
    }
)
_PROHIBITED_NAMES = re.compile(
    r"(?:^|[-_. ])(?:credentials?|secrets?|tokens?|"
    r"raw[-_. ]?(?:records?|exports?)|bank[-_. ]?statements?|"
    r"account[-_. ]?(?:numbers?|exports?)|"
    r"signed[-_. ]?(?:documents?|agreements?|contracts?)|"
    r"certificate[-_. ]?bundles?)(?:$|[-_. ])",
    re.IGNORECASE,
)
_PROHIBITED_COMPONENTS = frozenset(
    {
        "account-number-exports", "certificate-bundles", "raw-exports",
        "raw-records", "signed-documents", "statements",
    }
)
_REDACTED_PATH = "<redacted-path>"


def scan_private_data(root: Path, include_history: bool = True) -> list[Finding]:
    """Return deterministic metadata-only findings for all repository surfaces."""
    findings: set[Finding] = set(repository_integrity_findings(root))
    iterators: list[tuple[str, Iterable[Payload]]] = [
        ("worktree", iter_worktree_payloads(root)),
        ("index", iter_index_payloads(root)),
    ]
    if include_history:
        iterators.append(("history", iter_history_payloads(root)))
    for source, payloads in iterators:
        try:
            for payload in payloads:
                findings.update(_scan_payload(payload))
        except (OSError, subprocess.SubprocessError, EnumerationError, UnicodeError):
            findings.add(Finding("scanner-error", ".", source))
    return sorted(findings, key=lambda item: (item.path, item.source, item.category))


def _scan_payload(payload: Payload) -> set[Finding]:
    if payload.mode == "generated-python-cache":
        return set()
    path_categories = _text_categories(payload.path)
    unsafe_path = _unsafe_path(payload.path)
    display_path = _REDACTED_PATH if path_categories or unsafe_path else payload.path
    finding = lambda category: Finding(category, display_path, payload.source)
    results = {finding(category) for category in path_categories}
    if unsafe_path:
        results.add(finding("unsafe-path"))
    if _prohibited_filename(payload.path):
        results.add(finding("prohibited-filename"))

    if payload.mode in {"symlink", "120000"}:
        results.add(finding("symlink"))
        return results
    if payload.mode == "unreadable":
        results.add(finding("unreadable"))
        return results
    if payload.mode == "unsafe-traversal":
        results.add(finding("unsafe-traversal"))
        return results
    if payload.mode not in {"file", "100644", "100755"}:
        results.add(finding("non-regular"))
        return results
    if b"\0" in payload.data:
        results.add(finding("unsupported-binary"))
        return results
    try:
        text = payload.data.decode("utf-8", "strict")
    except UnicodeDecodeError:
        results.add(finding("undecodable-text"))
        return results
    results.update(finding(category) for category in _text_categories(text))
    return results


def _text_categories(text: str) -> set[str]:
    patterns = (
        ("email", _EMAIL),
        ("credential-token", _CREDENTIAL),
        ("private-key", _PRIVATE_KEY),
        ("government-id", _GOVERNMENT_ID),
        ("routing-account", _ROUTING_ACCOUNT),
        ("certificate", _CERTIFICATE),
        ("secret-environment", _SECRET_ASSIGNMENT),
    )
    categories = {category for category, pattern in patterns if pattern.search(text)}
    if any(_passes_luhn(candidate.group()) for candidate in _CARD_CANDIDATE.finditer(text)):
        categories.add("payment-card")
    return categories


def _prohibited_filename(path: str) -> bool:
    names = [part.lower() for part in Path(path).parts]
    for name in names:
        if name in _PROHIBITED_COMPONENTS:
            return True
        if name == ".env" or name.startswith(".env.") and name != ".env.example":
            return True
        if _PROHIBITED_NAMES.search(name):
            return True
    filename = names[-1] if names else ""
    if Path(filename).suffix in _PROHIBITED_SUFFIXES:
        return True
    return bool(re.search(r"\.(?:db|sqlite|sqlite3)-[^/]+$", filename))


def _unsafe_path(path: str) -> bool:
    return any(
        ord(character) < 32
        or ord(character) == 127
        or 0xD800 <= ord(character) <= 0xDFFF
        for character in path
    )


def _passes_luhn(value: str) -> bool:
    digits = [int(character) for character in value if character.isdigit()]
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0
