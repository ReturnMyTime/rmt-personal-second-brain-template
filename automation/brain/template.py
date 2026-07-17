"""Validate the public template and post-personalization content modes."""

from __future__ import annotations

import os
from pathlib import Path

from automation.brain.frontmatter import (
    FrontmatterError,
    governed_markdown,
    parse_note,
    validate_notes,
)
from automation.brain.graph import validate_graph


IDENTITY_TOKENS = ("__PERSON_NAME__", "__BRAIN_SLUG__")
DOMAIN_IDS = {
    "00-meta": "meta-moc",
    "01-self": "self-moc",
    "02-family-household": "family-household-moc",
    "03-health-wellness": "health-wellness-moc",
    "04-wealth-family-office": "wealth-family-office-moc",
    "05-home-assets": "home-assets-moc",
    "06-relationships-community": "relationships-community-moc",
    "07-business-portfolio": "business-portfolio-moc",
    "08-career-personal-brand": "career-personal-brand-moc",
    "09-lifestyle-experiences": "lifestyle-experiences-moc",
    "10-learning-knowledge": "learning-knowledge-moc",
    "11-administration-readiness": "administration-readiness-moc",
    "12-integrations": "integrations-moc",
}
UTILITY_IDS = {
    "projects": "projects-moc",
    "inbox": "inbox-moc",
    "archive": "archive-moc",
    "managed-agents": "managed-agents-moc",
}
TEMPLATE_IDS = {
    "README.md": "templates-moc",
    "note.md": "example-note-template",
    "entity.md": "example-entity-template",
    "moc.md": "example-moc-template",
    "decision.md": "example-decision-template",
    "project.md": "example-project-template",
    "agent.md": "example-agent-template",
    "runbook.md": "example-runbook-template",
}
TEMPLATE_TYPES = {
    "README.md": "moc",
    "note.md": "note",
    "entity.md": "entity",
    "moc.md": "moc",
    "decision.md": "decision",
    "project.md": "note",
    "agent.md": "agent",
    "runbook.md": "runbook",
}
TEMPLATE_FILES = frozenset(TEMPLATE_IDS)
GOVERNANCE_FILES = frozenset(
    {
        "00-meta/README.md",
        "00-meta/taxonomy.md",
        "00-meta/conventions.md",
        "00-meta/sensitivity-policy.md",
        "00-meta/mcp-and-retrieval.md",
        "00-meta/agent-scopes.md",
        "00-meta/glossary.md",
    }
)
RUNBOOK_IDS = {
    "managed-agents/runbooks/provision.md": "managed-agent-provision",
    "managed-agents/runbooks/maintain.md": "managed-agent-maintain",
    "managed-agents/runbooks/destroy.md": "managed-agent-destroy",
}
REQUIRED_MARKDOWN_FILES = (
    frozenset(GOVERNANCE_FILES)
    | frozenset(RUNBOOK_IDS)
    | frozenset(f"00-meta/_templates/{name}" for name in TEMPLATE_FILES)
    | frozenset(
        f"{directory}/README.md"
        for directory in set(DOMAIN_IDS) | set(UTILITY_IDS)
    )
)
OPTIONAL_MARKDOWN_FILES = frozenset({"README.md", "automation/README.md"})
ALLOWED_MARKDOWN_FILES = REQUIRED_MARKDOWN_FILES | OPTIONAL_MARKDOWN_FILES
RENDERED_CONTENT_TARGETS = (
    ALLOWED_MARKDOWN_FILES | frozenset({"00-meta/frontmatter.schema.json"})
)
TEMPLATE_CONTENT_FREE_ASSERTION = (
    "Template state: no active personal content is stored here."
)
MOC_SECTIONS = (
    "## What belongs here",
    "## What does not belong here",
    "## Git and secure vault boundary",
    "## Add the first evidence-backed note",
)


def validate_template_content(root: Path) -> list[str]:
    """Return stable errors when the repository is not a content-free template."""
    root = Path(root)
    errors: list[str] = []

    for relative in sorted(REQUIRED_MARKDOWN_FILES):
        if not _regular_file(root / relative):
            errors.append(f"{relative}: expected-path: regular file required")

    for directory in sorted(set(DOMAIN_IDS) | set(UTILITY_IDS)):
        path = root / directory
        if not _regular_directory(path):
            errors.append(f"{directory}: expected-path: regular directory required")

    expected_mocs = {**DOMAIN_IDS, **UTILITY_IDS}
    for directory, note_id in sorted(expected_mocs.items()):
        relative = f"{directory}/README.md"
        path = root / relative
        if not _regular_file(path):
            continue
        try:
            note = parse_note(path)
        except FrontmatterError:
            errors.append(f"{relative}: moc-contract: unreadable frontmatter")
            continue
        if note.fields.get("id") != note_id:
            errors.append(f"{relative}: moc-contract: unexpected id")
        if note.fields.get("type") != "moc":
            errors.append(f"{relative}: moc-contract: type must be moc")
        if TEMPLATE_CONTENT_FREE_ASSERTION not in note.body:
            errors.append(f"{relative}: content-neutral: assertion missing")
        for section in MOC_SECTIONS:
            if section not in note.body:
                errors.append(f"{relative}: content-neutral: required section missing")

    for directory in sorted(DOMAIN_IDS):
        if directory == "00-meta" or not _regular_directory(root / directory):
            continue
        markdown = _markdown_paths(root / directory)
        if markdown != [f"{directory}/README.md"]:
            errors.append(f"{directory}: domain-leaves: only README.md is allowed")

    template_root = root / "00-meta/_templates"
    if not _regular_directory(template_root):
        errors.append("00-meta/_templates: expected-path: regular directory required")
    else:
        found = {
            path.name
            for path in template_root.iterdir()
            if path.name.endswith(".md")
        }
        if found != set(TEMPLATE_FILES):
            errors.append("00-meta/_templates: template-set: unexpected Markdown files")
        for name in sorted(TEMPLATE_FILES - {"README.md"}):
            relative = f"00-meta/_templates/{name}"
            path = root / relative
            if not _regular_file(path):
                continue
            text = _read_text(path)
            if text is None or "EXAMPLE:" not in text or "evidence" not in text.lower():
                errors.append(f"{relative}: content-neutral: example guidance missing")
        for name, note_id in sorted(TEMPLATE_IDS.items()):
            relative = f"00-meta/_templates/{name}"
            path = root / relative
            if not _regular_file(path):
                continue
            try:
                note = parse_note(path)
            except FrontmatterError:
                continue
            expected_parent = "meta-moc" if name == "README.md" else "templates-moc"
            if note.fields.get("id") != note_id:
                errors.append(f"{relative}: template-contract: unexpected id")
            if note.fields.get("type") != TEMPLATE_TYPES[name]:
                errors.append(f"{relative}: template-contract: unexpected type")
            if note.fields.get("parent") != expected_parent:
                errors.append(f"{relative}: template-contract: unexpected parent")

    for relative, note_id in sorted(RUNBOOK_IDS.items()):
        path = root / relative
        if not _regular_file(path):
            continue
        try:
            note = parse_note(path)
        except FrontmatterError:
            continue
        if note.fields.get("id") != note_id:
            errors.append(f"{relative}: runbook-contract: unexpected id")
        if note.fields.get("type") != "runbook":
            errors.append(f"{relative}: runbook-contract: type must be runbook")
        if note.fields.get("parent") != "managed-agents-moc":
            errors.append(f"{relative}: runbook-contract: unexpected parent")

    roster = root / "managed-agents/agents"
    if not _regular_directory(roster):
        errors.append("managed-agents/agents: expected-path: regular directory required")
    else:
        entries = list(roster.iterdir())
        keep = roster / ".gitkeep"
        if (
            entries != [keep]
            or not _regular_file(keep)
            or keep.stat().st_size != 0
        ):
            errors.append("managed-agents/agents: roster: empty .gitkeep required")

    schema = root / "00-meta/frontmatter.schema.json"
    schema_text = _read_text(schema) if _regular_file(schema) else None
    if schema_text is None or IDENTITY_TOKENS[1] not in schema_text:
        errors.append("00-meta/frontmatter.schema.json: identity-token: brain slug missing")
    root_readme = root / "README.md"
    if os.path.lexists(root_readme):
        root_text = _read_text(root_readme) if _regular_file(root_readme) else None
        if root_text is None or IDENTITY_TOKENS[0] not in root_text:
            errors.append("README.md: identity-token: person name missing")

    for path in governed_markdown(root):
        relative = path.relative_to(root).as_posix()
        if relative not in ALLOWED_MARKDOWN_FILES:
            errors.append(f"{relative}: template-scaffold: unexpected Markdown")

    errors.extend(f"note-contract: {error}" for error in validate_notes(root))
    errors.extend(f"graph-contract: {error}" for error in validate_graph(root))
    return sorted(errors)


def validate_personalized_content(root: Path) -> list[str]:
    """Reject template-only tokens and assertions after personalization."""
    root = Path(root)
    errors: list[str] = []
    for relative in sorted(RENDERED_CONTENT_TARGETS):
        path = root / relative
        if not os.path.lexists(path):
            continue
        if not _regular_file(path):
            errors.append(f"{relative}: rendered-target: regular file required")
            continue
        text = _read_text(path)
        if text is None:
            continue
        for token in IDENTITY_TOKENS:
            if token in text:
                errors.append(f"{relative}: identity-token: unresolved placeholder")
        if TEMPLATE_CONTENT_FREE_ASSERTION in text:
            errors.append(f"{relative}: template-assertion: remove after personalization")
    errors.extend(f"note-contract: {error}" for error in validate_notes(root))
    errors.extend(f"graph-contract: {error}" for error in validate_graph(root))
    return sorted(errors)


def _regular_file(path: Path) -> bool:
    return os.path.lexists(path) and not path.is_symlink() and path.is_file()


def _regular_directory(path: Path) -> bool:
    return os.path.lexists(path) and not path.is_symlink() and path.is_dir()


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _markdown_paths(directory: Path) -> list[str]:
    root = directory.parent
    paths: list[str] = []
    for current, directories, files in os.walk(directory, followlinks=False):
        directories[:] = sorted(
            name
            for name in directories
            if not (Path(current) / name).is_symlink()
        )
        for name in sorted(files):
            if name.endswith(".md"):
                paths.append((Path(current) / name).relative_to(root).as_posix())
    return sorted(paths)
