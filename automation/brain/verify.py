"""Read-only, fixed-order verification for template and personalized brains."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from pathlib import Path, PurePosixPath
from typing import Literal

from automation.brain.filesystem import iter_worktree_payloads
from automation.brain.frontmatter import validate_notes
from automation.brain.generate import load_install_contract, rendered_targets
from automation.brain.graph import validate_graph
from automation.brain.privacy import scan_private_data
from automation.brain.scope import parse_scope_policy, validate_staged_scope
from automation.brain.site import validate_site
from automation.brain.template import (
    IDENTITY_TOKENS,
    RENDERED_CONTENT_TARGETS,
    TEMPLATE_CONTENT_FREE_ASSERTION,
    validate_personalized_content,
    validate_template_content,
)


Mode = Literal["template", "personalized"]
GATE_ORDER = (
    "frontmatter",
    "graph",
    "privacy",
    "identity",
    "scopes",
    "generated",
    "install",
    "site",
    "nonmutation",
)
EXPECTED_FAILURES = (
    OSError,
    UnicodeError,
    ValueError,
    subprocess.SubprocessError,
)


def verify_repository(root: Path, mode: Mode) -> list[str]:
    """Run every verification gate in fixed order without writing."""
    if mode not in {"template", "personalized"}:
        raise ValueError("verification mode must be explicit")
    root = Path(root)
    before, before_errors = _capture_state(root)
    errors: list[str] = []

    errors.extend(_run_gate("frontmatter", lambda: validate_notes(root)))
    errors.extend(_run_gate("graph", lambda: validate_graph(root)))
    errors.extend(_run_privacy_gate(root))
    identity_validator = (
        validate_template_content
        if mode == "template"
        else validate_personalized_content
    )
    errors.extend(_run_gate("identity", lambda: identity_validator(root)))
    errors.extend(_run_gate("scopes", lambda: _validate_scopes(root)))
    errors.extend(_run_gate("generated", lambda: _validate_generated(root)))

    install_errors, contract = _safe_install(root)
    errors.extend(_prefix("install", install_errors))
    errors.extend(_run_gate("site", lambda: validate_site(root, contract)))

    after, after_errors = _capture_state(root)
    nonmutation = [*before_errors, *after_errors]
    if before is not None and after is not None and before != after:
        nonmutation.append("repository state changed during verification")
    errors.extend(_prefix("nonmutation", nonmutation))
    return errors


def detect_repository_mode(root: Path) -> Mode:
    """Detect mode only from immutable rendered identity markers."""
    root = Path(root)
    tokens = {token: False for token in IDENTITY_TOKENS}
    assertion = False
    try:
        for relative in sorted(RENDERED_CONTENT_TARGETS):
            path = root / relative
            if not os.path.lexists(path):
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError("identity target is not a regular file")
            text = path.read_text(encoding="utf-8")
            for token in tokens:
                tokens[token] = tokens[token] or token in text
            assertion = assertion or TEMPLATE_CONTENT_FREE_ASSERTION in text
    except (OSError, UnicodeError) as error:
        raise ValueError("identity targets are unreadable") from error
    markers = (*tokens.values(), assertion)
    if all(markers):
        return "template"
    if not any(markers):
        return "personalized"
    raise ValueError("identity mode is ambiguous")


def _run_gate(category: str, operation) -> list[str]:
    try:
        findings = operation()
    except EXPECTED_FAILURES:
        findings = ["gate could not be evaluated"]
    return _prefix(category, findings)


def _run_privacy_gate(root: Path) -> list[str]:
    try:
        findings = scan_private_data(root, include_history=True)
        messages = [
            f"{finding.category} at {finding.path} ({finding.source})"
            for finding in findings
        ]
    except EXPECTED_FAILURES:
        messages = ["gate could not be evaluated"]
    return _prefix("privacy", messages)


def _validate_scopes(root: Path) -> list[str]:
    policy = _committed_scope_policy(root)
    if policy is None:
        path = root / "00-meta/agent-scopes.md"
        if path.is_symlink() or not path.is_file():
            return ["committed policy is unavailable"]
        try:
            policy = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return ["committed policy is unavailable"]
    try:
        parse_scope_policy(policy)
    except ValueError:
        return ["committed policy is invalid"]
    return validate_staged_scope(root, "human")


def _validate_generated(root: Path) -> list[str]:
    expected = rendered_targets(root)
    errors: list[str] = []
    for relative in sorted(expected):
        path = root / relative
        if path.is_symlink() or not path.is_file():
            errors.append(f"{relative}: regular generated file required")
            continue
        try:
            actual = path.read_bytes()
        except OSError:
            errors.append(f"{relative}: generated file is unreadable")
            continue
        if actual != expected[relative]:
            errors.append(f"{relative}: generated bytes have drifted")
    return errors


def _validate_install(root: Path) -> tuple[list[str], dict[str, object]]:
    try:
        return [], load_install_contract(root)
    except (OSError, UnicodeError, ValueError):
        return ["strict installation contract is invalid"], {}


def _safe_install(root: Path) -> tuple[list[str], dict[str, object]]:
    try:
        errors, contract = _validate_install(root)
    except EXPECTED_FAILURES:
        return ["gate could not be evaluated"], {}
    return sorted(errors), contract


def _committed_scope_policy(root: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "show", "HEAD:00-meta/agent-scopes.md"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            env=_git_environment(),
        )
    except (OSError, UnicodeError):
        return None
    return result.stdout if result.returncode == 0 else None


def _capture_state(root: Path) -> tuple[object | None, list[str]]:
    """Capture Git-visible regular files and index/worktree identities."""
    commands = (
        ("paths", ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]),
        ("status", ["git", "status", "--porcelain=v2", "-z", "--untracked-files=all"]),
        ("index", ["git", "ls-files", "--stage", "-z"]),
    )
    outputs: dict[str, bytes] = {}
    for name, command in commands:
        try:
            result = subprocess.run(
                command,
                cwd=root,
                capture_output=True,
                check=False,
                env=_git_environment(),
            )
        except OSError:
            return None, ["Git state is unavailable"]
        if result.returncode != 0:
            return None, ["Git state is unavailable"]
        outputs[name] = result.stdout

    files: list[tuple[str, int, str]] = []
    try:
        raw_paths = [raw for raw in outputs["paths"].split(b"\0") if raw]
        payloads = {payload.path: payload for payload in iter_worktree_payloads(root)}
        for raw in raw_paths:
            relative = raw.decode("utf-8", "strict")
            pure = PurePosixPath(relative)
            if pure.is_absolute() or ".." in pure.parts or "." in pure.parts:
                return None, ["Git path set is unsafe"]
            payload = payloads.get(relative)
            if payload is None or payload.mode != "file":
                return None, ["Git path set contains a non-regular entry"]
            permissions = _safe_permissions(root, pure)
            if permissions is None:
                return None, ["Git path set contains an unsafe entry"]
            digest = hashlib.sha256(payload.data).hexdigest()
            files.append((relative, permissions, digest))
    except (OSError, UnicodeError):
        return None, ["repository files are unreadable"]
    state = (tuple(files), outputs["status"], outputs["index"])
    return state, []


def _safe_permissions(root: Path, relative: PurePosixPath) -> int | None:
    current = root
    try:
        for index, part in enumerate(relative.parts):
            current /= part
            metadata = current.lstat()
            if stat.S_ISLNK(metadata.st_mode):
                return None
            final = index == len(relative.parts) - 1
            if final and not stat.S_ISREG(metadata.st_mode):
                return None
            if not final and not stat.S_ISDIR(metadata.st_mode):
                return None
    except OSError:
        return None
    return stat.S_IMODE(metadata.st_mode)


def _git_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    return environment


def _prefix(category: str, findings) -> list[str]:
    return [f"{category}: {finding}" for finding in sorted(set(findings))]
