"""Fail-closed, one-time personalization for the public brain template."""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from automation.brain.bootstrap_files import (
    RootGuard,
    TrackedFile,
    candidate_tree,
    establish_root,
    require_clean_tracked,
    safe_relative,
    tracked_snapshot,
    transactional_apply,
)
from automation.brain.generate import (
    load_install_contract,
    render_html_install,
    render_readme_install,
    replace_marked_block,
)
from automation.brain.github import Runner, _prove_private_remote, run_command
from automation.brain.privacy import scan_private_data
from automation.brain.site import validate_site
from automation.brain.template import (
    DOMAIN_IDS,
    IDENTITY_TOKENS,
    TEMPLATE_CONTENT_FREE_ASSERTION,
    UTILITY_IDS,
    validate_personalized_content,
    validate_template_content,
)


@dataclass(frozen=True)
class BootstrapRequest:
    name: str
    slug: str
    dry_run: bool = False


@dataclass(frozen=True)
class BootstrapResult:
    changed: tuple[str, ...]
    messages: tuple[str, ...]


class BootstrapFailure(RuntimeError):
    """Stable public bootstrap failure category without private payloads."""

    _CATEGORIES = frozenset(
        {
            "github-cli-unavailable",
            "github-authentication-required",
            "private-remote-gate",
        }
    )

    def __init__(self, category: str, _private_detail: object = None) -> None:
        if category not in self._CATEGORIES:
            category = "private-remote-gate"
        self.category = category
        super().__init__(f"{category}: bootstrap failed")


_PERSON_TOKEN = "__PERSON_NAME__"
_SLUG_TOKEN = "__BRAIN_SLUG__"
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_NAME_PUNCTUATION = frozenset({" ", "-", "'", "’", "."})
_MOC_PATHS = frozenset(
    f"{directory}/README.md" for directory in set(DOMAIN_IDS) | set(UTILITY_IDS)
)
_TARGET_PATHS = tuple(sorted({"README.md", "00-meta/frontmatter.schema.json", *_MOC_PATHS}))


def plan_bootstrap(root: Path, request: BootstrapRequest) -> dict[str, bytes]:
    """Return deterministic personalized bytes without writing to the repository."""
    _validate_request(request)
    guard = establish_root(Path(root))
    canonical = guard.canonical
    snapshot = _capture_template_snapshot(canonical, guard)
    candidate: dict[str, bytes] = {}
    for relative in _TARGET_PATHS:
        try:
            text = snapshot[relative].data.decode("utf-8", "strict")
        except UnicodeError as error:
            raise RuntimeError("template-state: rendered target is unreadable") from error
        if relative == "README.md":
            rendered = text.replace(_PERSON_TOKEN, request.name, 1)
        elif relative == "00-meta/frontmatter.schema.json":
            rendered = text.replace(_SLUG_TOKEN, request.slug, 1)
        else:
            rendered = text.replace(
                TEMPLATE_CONTENT_FREE_ASSERTION + "\n\n", "", 1
            )
        if rendered == text:
            raise RuntimeError("template-state: personalization target did not change")
        if any(token in rendered for token in IDENTITY_TOKENS):
            raise ValueError("bootstrap-request: identity placeholder is unsafe")
        if TEMPLATE_CONTENT_FREE_ASSERTION in rendered:
            raise ValueError("bootstrap-request: template assertion is unsafe")
        candidate[relative] = rendered.encode("utf-8")
    if tracked_snapshot(canonical, guard) != snapshot:
        raise RuntimeError("template-state: repository changed during planning")
    return candidate


def validate_candidate(root: Path, candidate: dict[str, bytes]) -> list[str]:
    """Validate a complete candidate against an isolated tracked snapshot."""
    try:
        canonical = establish_root(Path(root)).canonical
        guard = establish_root(canonical)
        if not _valid_candidate_shape(candidate):
            return ["candidate-shape: exact rendered path set required"]
        aliases = {
            unicodedata.normalize("NFC", relative).casefold() for relative in candidate
        }
        if len(aliases) != len(candidate):
            return ["candidate-shape: path aliases are not allowed"]
        snapshot = tracked_snapshot(canonical, guard)
        if any(relative not in snapshot for relative in _TARGET_PATHS):
            return ["candidate-shape: rendered target is not tracked"]
        with candidate_tree(snapshot, candidate) as isolated:
            return _validate_personalized_tree(isolated)
    except (OSError, RuntimeError, UnicodeError, ValueError):
        return ["candidate-validation: unable to prove candidate safety"]


def apply_candidate(
    root: Path,
    candidate: dict[str, bytes],
    replace: Callable[[str | os.PathLike[str], str | os.PathLike[str]], None] = os.replace,
) -> None:
    """Atomically apply a previously validated candidate or restore originals."""
    if not _valid_candidate_shape(candidate):
        raise RuntimeError("candidate-shape: exact rendered path set required")
    transactional_apply(Path(root), candidate, _TARGET_PATHS, replace)


def bootstrap(
    root: Path,
    request: BootstrapRequest,
    runner: Runner = run_command,
) -> BootstrapResult:
    """Validate, plan, prove, and transactionally personalize once."""
    _validate_request(request)
    guard = establish_root(Path(root))
    require_clean_tracked(guard.canonical, guard)
    _capture_template_snapshot(guard.canonical, guard)
    visibility_errors, remote_identity = _prove_private_remote(
        guard.canonical, runner
    )
    if visibility_errors or remote_identity is None:
        raise BootstrapFailure(_remote_failure_category(visibility_errors))
    if scan_private_data(guard.canonical, include_history=True):
        raise RuntimeError("privacy-contract: original repository failed")
    candidate = plan_bootstrap(guard.canonical, request)
    candidate_errors = validate_candidate(guard.canonical, candidate)
    if candidate_errors:
        raise RuntimeError("candidate-validation: failed")
    require_clean_tracked(guard.canonical, guard)
    _capture_template_snapshot(guard.canonical, guard)
    if scan_private_data(guard.canonical, include_history=True):
        raise RuntimeError("privacy-contract: original repository failed")
    if plan_bootstrap(guard.canonical, request) != candidate:
        raise RuntimeError("candidate-validation: repository changed")
    changed = tuple(sorted(candidate))
    commands = _review_commands(changed)
    if request.dry_run:
        second_errors, second_identity = _prove_private_remote(
            guard.canonical, runner
        )
        if second_errors or second_identity != remote_identity:
            raise BootstrapFailure(_remote_failure_category(second_errors))
        return BootstrapResult(
            changed,
            (f"DRY RUN: {len(changed)} tracked files would change.", *commands),
        )

    contract = load_install_contract(guard.canonical)
    success = contract["success_line"]
    if not isinstance(success, str):
        raise RuntimeError("install-contract: invalid success line")
    tracked_snapshot(guard.canonical, guard)
    second_errors, second_identity = _prove_private_remote(
        guard.canonical, runner
    )
    if second_errors or second_identity != remote_identity:
        raise BootstrapFailure(_remote_failure_category(second_errors))
    transactional_apply(
        guard.canonical,
        candidate,
        _TARGET_PATHS,
        os.replace,
        lambda: _validate_personalized_tree(
            guard.canonical, include_history=True
        ),
    )
    return BootstrapResult(changed, (success, *commands))


def _remote_failure_category(errors: list[str]) -> str:
    if "github-visibility: gh executable is unavailable" in errors:
        return "github-cli-unavailable"
    if "github-visibility: GitHub authentication is required" in errors:
        return "github-authentication-required"
    return "private-remote-gate"


def _validate_request(request: BootstrapRequest) -> None:
    if type(request) is not BootstrapRequest or type(request.dry_run) is not bool:
        raise ValueError("bootstrap-request: invalid shape")
    name = request.name
    if type(name) is not str:
        raise ValueError("bootstrap-request: invalid name")
    try:
        normalized_name = unicodedata.normalize("NFC", name)
        encoded_name = name.encode("utf-8", "strict")
    except UnicodeError as error:
        raise ValueError("bootstrap-request: invalid name") from error
    if (
        not name
        or name != name.strip()
        or name != normalized_name
        or len(name) > 80
        or len(encoded_name) > 160
        or any(token in name for token in (*IDENTITY_TOKENS, TEMPLATE_CONTENT_FREE_ASSERTION))
        or not any(unicodedata.category(character).startswith("L") for character in name)
        or any(
            not (unicodedata.category(character)[0] in {"L", "M"} or character in _NAME_PUNCTUATION)
            for character in name
        )
    ):
        raise ValueError("bootstrap-request: invalid name")
    slug = request.slug
    if (
        type(slug) is not str
        or len(slug) > 63
        or not _SLUG.fullmatch(slug)
        or "/" in slug
        or "--" in slug
    ):
        raise ValueError("bootstrap-request: invalid slug")


def _valid_candidate_shape(candidate: object) -> bool:
    if type(candidate) is not dict:
        return False
    if any(
        type(relative) is not str
        or not safe_relative(relative)
        or type(data) is not bytes
        for relative, data in candidate.items()
    ):
        return False
    return tuple(sorted(candidate)) == _TARGET_PATHS


def _capture_template_snapshot(
    root: Path, guard: RootGuard
) -> dict[str, TrackedFile]:
    snapshot = tracked_snapshot(root, guard)
    if any(relative not in snapshot for relative in _TARGET_PATHS):
        raise RuntimeError("template-state: rendered target is not tracked")
    with candidate_tree(snapshot, {}) as isolated:
        if validate_template_content(isolated):
            raise RuntimeError("template-state: contract failed")
    _require_template_snapshot(snapshot)
    return snapshot


def _require_template_snapshot(snapshot: dict[str, TrackedFile]) -> None:
    locations = {token: [] for token in IDENTITY_TOKENS}
    assertions: list[str] = []
    try:
        for relative in _TARGET_PATHS:
            text = snapshot[relative].data.decode("utf-8", "strict")
            for token in IDENTITY_TOKENS:
                locations[token].extend([relative] * text.count(token))
            assertions.extend(
                [relative] * text.count(TEMPLATE_CONTENT_FREE_ASSERTION)
            )
    except (AttributeError, KeyError, UnicodeError) as error:
        raise RuntimeError("template-state: invalid index snapshot") from error
    if locations[_PERSON_TOKEN] != ["README.md"]:
        raise RuntimeError("template-state: person token count mismatch")
    if locations[_SLUG_TOKEN] != ["00-meta/frontmatter.schema.json"]:
        raise RuntimeError("template-state: slug token count mismatch")
    if sorted(assertions) != sorted(_MOC_PATHS):
        raise RuntimeError("template-state: assertion set mismatch")


def _validate_personalized_tree(
    root: Path, include_history: bool = False
) -> list[str]:
    errors = list(validate_personalized_content(root))
    findings = scan_private_data(root, include_history=include_history)
    errors.extend(
        f"privacy-contract: {finding.category}:{finding.path}:{finding.source}"
        for finding in findings
    )
    try:
        contract = load_install_contract(root)
        readme = (root / "README.md").read_text(encoding="utf-8")
        expected_readme = replace_marked_block(
            readme, "install:v1", render_readme_install(contract)
        )
        if readme != expected_readme:
            errors.append("install-docs: README generated block has drifted")
        html = (root / "docs/index.html").read_text(encoding="utf-8")
        expected_html = replace_marked_block(
            html, "install:v1", render_html_install(contract)
        )
        if html != expected_html:
            errors.append("install-docs: Pages generated block has drifted")
        errors.extend(f"site-contract: {error}" for error in validate_site(root, contract))
    except (OSError, UnicodeError, ValueError):
        errors.append("install-docs: validation unavailable")
    return sorted(set(errors))


def _review_commands(changed: tuple[str, ...]) -> tuple[str, ...]:
    paths = " ".join(changed)
    return (
        f"Review: git diff -- {paths}",
        f"Optional stage: git add -- {paths}",
        'Optional commit: git commit -m "chore: personalize second brain"',
        "Optional push after review: git push",
    )
