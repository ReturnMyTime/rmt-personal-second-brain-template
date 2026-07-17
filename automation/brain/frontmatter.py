"""Parse and validate the repository's deliberately small frontmatter format."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class Note:
    path: Path
    fields: dict[str, object]
    body: str


REQUIRED_FIELDS = frozenset(
    {
        "id",
        "title",
        "type",
        "status",
        "sensitivity",
        "summary",
        "owner",
        "created",
        "updated",
        "tags",
    }
)
OPTIONAL_FIELDS = frozenset({"related", "parent", "source", "sha256"})
ALLOWED_FIELDS = REQUIRED_FIELDS | OPTIONAL_FIELDS
NOTE_TYPES = frozenset(
    {
        "note",
        "reference",
        "policy",
        "sop",
        "runbook",
        "playbook",
        "decision",
        "entity",
        "persona",
        "product",
        "product-detail",
        "script",
        "service",
        "campaign",
        "moc",
        "source",
        "meeting",
        "agent",
    }
)
STATUSES = frozenset({"draft", "active", "authoritative", "archived"})
SENSITIVITIES = frozenset({"public", "internal", "confidential"})
KEBAB_CASE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SHA256 = re.compile(r"^[a-f0-9]{64}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


class FrontmatterError(ValueError):
    """A safe, body-free description of malformed frontmatter."""


def parse_note(path: Path) -> Note:
    """Parse a note without invoking YAML or evaluating input."""
    if path.is_symlink():
        raise FrontmatterError("symbolic link not allowed")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise FrontmatterError("undecodable utf-8") from error
    except OSError as error:
        raise FrontmatterError(f"unreadable file ({error.__class__.__name__})") from error

    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        raise FrontmatterError("missing opening delimiter")

    closing_index = next(
        (
            index
            for index, line in enumerate(lines[1:], start=1)
            if line.rstrip("\r\n") == "---"
        ),
        None,
    )
    if closing_index is None:
        raise FrontmatterError("unterminated frontmatter")

    fields: dict[str, object] = {}
    for line_number, line in enumerate(lines[1:closing_index], start=2):
        raw_line = line.rstrip("\r\n")
        if not raw_line or raw_line.lstrip().startswith("#"):
            continue
        if raw_line[0].isspace():
            raise FrontmatterError(f"unsupported nested value at line {line_number}")
        key, separator, raw_value = raw_line.partition(":")
        if not separator or not KEY.fullmatch(key):
            raise FrontmatterError(f"malformed field at line {line_number}")
        if key in fields:
            raise FrontmatterError(f"duplicate key {key}")
        fields[key] = _parse_value(raw_value.strip(), line_number)

    body_lines = lines[closing_index + 1 :]
    if body_lines and body_lines[0] in {"\n", "\r\n"}:
        body_lines = body_lines[1:]
    return Note(path=path, fields=fields, body="".join(body_lines))


def governed_markdown(root: Path) -> list[Path]:
    """Return Markdown notes, excluding only repository-private control paths."""
    governed: list[Path] = []
    for path in root.rglob("*.md"):
        relative = path.relative_to(root)
        parts = relative.parts
        if ".git" in parts or ".worktrees" in parts:
            continue
        if len(parts) >= 2 and parts[0] == "docs" and parts[1] == "superpowers":
            continue
        if len(parts) == 1 and parts[0] in {"AGENTS.md", "CHANGELOG.md"}:
            continue
        if not path.is_symlink() and not path.is_file():
            continue
        governed.append(path)
    return sorted(governed, key=lambda path: path.relative_to(root).as_posix())


def validate_notes(root: Path) -> list[str]:
    """Validate all governed notes and return deterministic, body-free errors."""
    errors: list[str] = []
    parsed: list[Note] = []

    for path in governed_markdown(root):
        display_path = path.relative_to(root).as_posix()
        try:
            parsed.append(parse_note(path))
        except FrontmatterError as error:
            errors.append(f"{display_path}: frontmatter: {error}")

    ids: dict[str, list[str]] = {}
    for parsed_note in parsed:
        display_path = parsed_note.path.relative_to(root).as_posix()
        fields = parsed_note.fields

        for field in sorted(REQUIRED_FIELDS - fields.keys()):
            errors.append(f"{display_path}: missing-field: {field}")
        for field in sorted(fields.keys() - ALLOWED_FIELDS):
            errors.append(f"{display_path}: unknown-field: {field}")

        note_id = fields.get("id")
        if not _is_kebab(note_id):
            errors.append(f"{display_path}: invalid-id: must be lowercase kebab-case")
        else:
            ids.setdefault(note_id, []).append(display_path)

        if not _is_nonempty_string(fields.get("title")):
            errors.append(f"{display_path}: invalid-title: must be a nonempty string")

        note_type = fields.get("type")
        if note_type not in NOTE_TYPES:
            errors.append(f"{display_path}: invalid-type: unsupported value")

        status = fields.get("status")
        if status not in STATUSES:
            errors.append(f"{display_path}: invalid-status: unsupported value")

        sensitivity = fields.get("sensitivity")
        if sensitivity not in SENSITIVITIES:
            errors.append(f"{display_path}: invalid-sensitivity: unsupported value")

        summary = fields.get("summary")
        if not isinstance(summary, str) or not 1 <= len(summary) <= 400:
            errors.append(f"{display_path}: invalid-summary: must be 1..400 characters")

        if not _is_kebab(fields.get("owner")):
            errors.append(f"{display_path}: invalid-owner: must be lowercase kebab-case")

        created = _calendar_date(fields.get("created"))
        updated = _calendar_date(fields.get("updated"))
        if created is None:
            errors.append(f"{display_path}: invalid-date: created")
        if updated is None:
            errors.append(f"{display_path}: invalid-date: updated")
        if created is not None and updated is not None and updated < created:
            errors.append(f"{display_path}: date-order: updated precedes created")

        tags = fields.get("tags")
        if not (
            isinstance(tags, list)
            and tags
            and all(_is_kebab(tag) for tag in tags)
        ):
            errors.append(f"{display_path}: invalid-tags: nonempty kebab-case string array required")

        related = fields.get("related")
        if related is not None and not (
            isinstance(related, list) and all(_is_kebab(item) for item in related)
        ):
            errors.append(f"{display_path}: invalid-related: kebab-case string array required")

        parent = fields.get("parent")
        if parent is not None and not _is_kebab(parent):
            errors.append(f"{display_path}: invalid-parent: lowercase kebab-case id required")

        source = fields.get("source")
        if source is not None and not isinstance(source, str):
            errors.append(f"{display_path}: invalid-source: string required")

        sha256 = fields.get("sha256")
        if sha256 is not None and not (
            isinstance(sha256, str) and SHA256.fullmatch(sha256)
        ):
            errors.append(f"{display_path}: invalid-sha256: 64 lowercase hex characters required")

    for note_id, paths in ids.items():
        if len(paths) > 1:
            errors.extend(f"{path}: duplicate-id: {note_id}" for path in paths)

    return sorted(errors)


def _parse_value(value: str, line_number: int) -> object:
    if value.startswith("["):
        return _parse_array(value, line_number)
    if value.startswith("{") or value.endswith("}"):
        raise FrontmatterError(f"unsupported nested value at line {line_number}")
    return _parse_scalar(value, line_number)


def _parse_array(value: str, line_number: int) -> list[str]:
    if not value.endswith("]"):
        raise FrontmatterError(f"unterminated array at line {line_number}")
    inner = value[1:-1].strip()
    if not inner:
        return []

    raw_items: list[str] = []
    start = 0
    quote: str | None = None
    escaped = False
    for index, character in enumerate(inner):
        if escaped:
            escaped = False
            continue
        if quote == '"' and character == "\\":
            escaped = True
            continue
        if character in {"'", '"'}:
            if quote is None:
                quote = character
            elif quote == character:
                quote = None
            continue
        if quote is None and character == ",":
            raw_items.append(inner[start:index].strip())
            start = index + 1
        elif quote is None and character in "[]{}":
            raise FrontmatterError(f"unsupported nested value at line {line_number}")
    if quote is not None:
        raise FrontmatterError(f"unterminated quote at line {line_number}")
    raw_items.append(inner[start:].strip())
    if any(not item for item in raw_items):
        raise FrontmatterError(f"empty array item at line {line_number}")

    items = [_parse_scalar(item, line_number) for item in raw_items]
    if not all(isinstance(item, str) for item in items):
        raise FrontmatterError(f"non-string array item at line {line_number}")
    return items


def _parse_scalar(value: str, line_number: int) -> str:
    if not value:
        return ""
    if value[0] == '"':
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as error:
            raise FrontmatterError(f"invalid quoted scalar at line {line_number}") from error
        if not isinstance(parsed, str):
            raise FrontmatterError(f"non-string scalar at line {line_number}")
        return parsed
    if value[0] == "'":
        if len(value) < 2 or value[-1] != "'":
            raise FrontmatterError(f"unterminated quote at line {line_number}")
        inner = value[1:-1]
        parsed: list[str] = []
        index = 0
        while index < len(inner):
            if inner[index] != "'":
                parsed.append(inner[index])
                index += 1
                continue
            if index + 1 >= len(inner) or inner[index + 1] != "'":
                raise FrontmatterError(
                    f"malformed single-quoted scalar at line {line_number}"
                )
            parsed.append("'")
            index += 2
        return "".join(parsed)
    if value[-1] in {"'", '"'} or any(character in value for character in "[]{}"):
        raise FrontmatterError(f"unsupported scalar at line {line_number}")
    return value


def _is_kebab(value: object) -> bool:
    return isinstance(value, str) and KEBAB_CASE.fullmatch(value) is not None


def _is_nonempty_string(value: object) -> bool:
    return isinstance(value, str) and len(value) >= 1


def _calendar_date(value: object) -> date | None:
    if not isinstance(value, str) or DATE.fullmatch(value) is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None
