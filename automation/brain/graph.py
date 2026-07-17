"""Validate parent, related-note, and wikilink graph edges."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from automation.brain.frontmatter import (
    KEBAB_CASE,
    FrontmatterError,
    Note,
    governed_markdown,
    parse_note,
)


WIKILINK = re.compile(r"(?<!`)\[\[([a-z0-9][a-z0-9-]*)(?:\|[^\]]+)?\]\](?!`)")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})[^\r\n]*$")
BACKTICK_RUN = re.compile(r"`+")


def validate_graph(root: Path) -> list[str]:
    """Return deterministic, body-free errors for every graph edge."""
    errors: list[str] = []
    notes: list[Note] = []
    for path in governed_markdown(root):
        display_path = path.relative_to(root).as_posix()
        try:
            notes.append(parse_note(path))
        except FrontmatterError as error:
            errors.append(f"{display_path}: frontmatter: {error}")

    id_counts = Counter(
        note.fields["id"]
        for note in notes
        if _valid_id(note.fields.get("id"))
    )
    ids = {note_id for note_id, count in id_counts.items() if count == 1}

    for note in notes:
        display_path = note.path.relative_to(root).as_posix()
        note_id = note.fields.get("id")
        if isinstance(note_id, str) and id_counts[note_id] > 1:
            errors.append(f"{display_path}: duplicate-id: {note_id}")

        parent = note.fields.get("parent")
        if parent is None:
            if not _is_root_moc(note, root):
                errors.append(f"{display_path}: parent: missing")
        elif not isinstance(parent, str):
            errors.append(f"{display_path}: parent: must be one scalar id")
        elif not _valid_id(parent):
            errors.append(f"{display_path}: parent: invalid id")
        elif parent not in ids:
            errors.append(f"{display_path}: parent: {parent}")

        related = note.fields.get("related")
        if related is not None:
            if not isinstance(related, list):
                errors.append(f"{display_path}: related: must be an array")
            else:
                for target in related:
                    if not isinstance(target, str):
                        errors.append(f"{display_path}: related: must contain scalar ids")
                    elif not _valid_id(target):
                        errors.append(f"{display_path}: related: invalid id")
                    elif target not in ids:
                        errors.append(f"{display_path}: related: {target}")

        for target in WIKILINK.findall(_active_prose(note.body)):
            if target not in ids:
                errors.append(f"{display_path}: wikilink: {target}")

    return sorted(errors)


def _is_root_moc(note: Note, root: Path) -> bool:
    relative = note.path.relative_to(root)
    return (
        len(relative.parts) <= 2
        and relative.name.lower() == "readme.md"
        and note.fields.get("type") == "moc"
    )


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and KEBAB_CASE.fullmatch(value) is not None


def _active_prose(body: str) -> str:
    active: list[str] = []
    tick_positions = _tick_positions(body)
    tick_cursors: dict[int, int] = {}
    fence_positions = _fence_positions(body)
    fence_cursor = 0
    fence_character: str | None = None
    fence_length = 0
    inline_ticks = 0
    in_comment = False
    body_offset = 0

    for line in body.splitlines(keepends=True):
        line_offset = body_offset
        body_offset += len(line)
        without_newline = line.rstrip("\r\n")
        if fence_character is not None:
            if _is_closing_fence(without_newline, fence_character, fence_length):
                fence_character = None
                fence_length = 0
            continue

        if not in_comment and inline_ticks == 0:
            match = FENCE.match(without_newline)
            if match is not None:
                marker = match.group(1)
                fence_character = marker[0]
                fence_length = len(marker)
                continue

        index = 0
        while index < len(line):
            if inline_ticks:
                if line[index] == "`":
                    run_length = _marker_run(line, index, "`")
                    if run_length == inline_ticks:
                        inline_ticks = 0
                    index += run_length
                else:
                    index += 1
                continue

            if in_comment:
                comment_end = line.find("-->", index)
                if comment_end == -1:
                    break
                in_comment = False
                index = comment_end + 3
                continue

            if line.startswith("<!--", index):
                in_comment = True
                index += 4
                continue

            if line[index] == "`":
                run_length = _marker_run(line, index, "`")
                absolute_position = line_offset + index
                positions = tick_positions[run_length]
                tick_cursor = tick_cursors.get(run_length, 0)
                while (
                    tick_cursor < len(positions)
                    and positions[tick_cursor] <= absolute_position
                ):
                    tick_cursor += 1
                tick_cursors[run_length] = tick_cursor
                while (
                    fence_cursor < len(fence_positions)
                    and fence_positions[fence_cursor] <= absolute_position
                ):
                    fence_cursor += 1
                next_tick = (
                    positions[tick_cursor]
                    if tick_cursor < len(positions)
                    else None
                )
                next_fence = (
                    fence_positions[fence_cursor]
                    if fence_cursor < len(fence_positions)
                    else None
                )
                if next_tick is not None and (
                    next_fence is None or next_tick < next_fence
                ):
                    inline_ticks = run_length
                else:
                    active.extend(line[index : index + run_length])
                index += run_length
                continue

            active.append(line[index])
            index += 1

    return "".join(active)


def _is_closing_fence(line: str, character: str, minimum_length: int) -> bool:
    stripped = line.strip()
    return re.fullmatch(
        re.escape(character) + "{" + str(minimum_length) + ",}",
        stripped,
    ) is not None


def _marker_run(text: str, start: int, marker: str) -> int:
    end = start
    while end < len(text) and text[end] == marker:
        end += 1
    return end - start


def _tick_positions(text: str) -> dict[int, list[int]]:
    positions: dict[int, list[int]] = {}
    for match in BACKTICK_RUN.finditer(text):
        positions.setdefault(len(match.group()), []).append(match.start())
    return positions


def _fence_positions(text: str) -> list[int]:
    positions: list[int] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        if FENCE.match(line.rstrip("\r\n")) is not None:
            positions.append(offset)
        offset += len(line)
    return positions
