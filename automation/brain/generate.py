"""Load and render the single public installation contract."""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path

from automation.brain.frontmatter import governed_markdown, parse_note, validate_notes


STEP_ORDER = ("create-private", "clone", "agent-bootstrap", "verify")
FIXED_VALUES = {
    "headline": "Build a private second brain your AI can actually operate.",
    "template_repo": "ReturnMyTime/rmt-personal-second-brain-template",
    "template_url": "https://github.com/ReturnMyTime/rmt-personal-second-brain-template/generate",
    "repository_url": "https://github.com/ReturnMyTime/rmt-personal-second-brain-template",
    "visibility": "private",
    "gh_auth_login": "gh auth login",
    "gh_auth_status": "gh auth status",
    "agent_command": 'python3 automation/scripts/bootstrap.py --name "Your Name" --slug your-name',
    "windows_command": 'py automation/scripts/bootstrap.py --name "Your Name" --slug your-name',
    "verify_command": "python3 automation/scripts/verify.py",
    "aoa_url": "https://aoa.community/",
    "success_line": "OK: personalized private brain passes all verification gates.",
}
CONTRACT_KEYS = frozenset({*FIXED_VALUES, "agent_prompt", "steps"})
STEP_KEYS = frozenset({"id", "title", "instructions"})
MARKER_NAME = re.compile(r"^[a-z0-9]+(?::[a-z0-9]+)*$")
RENDER_CONTROLS = ("<!--", "-->", "```", "~~~", "install:v1", ":start", ":end")


def load_install_contract(root: Path) -> dict[str, object]:
    """Load the strict, version-controlled install contract."""
    path = Path(root) / "docs/install-contract.json"
    try:
        contract = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("install contract is unreadable") from error
    if not isinstance(contract, dict) or set(contract) != CONTRACT_KEYS:
        raise ValueError("install contract has missing or unknown keys")
    for key, value in FIXED_VALUES.items():
        if contract.get(key) != value:
            raise ValueError(f"install contract has an invalid {key}")
    _require_string_array(contract["agent_prompt"], "agent_prompt")
    steps = contract["steps"]
    if not isinstance(steps, list) or len(steps) != len(STEP_ORDER):
        raise ValueError("install contract requires four steps")
    for expected_id, step in zip(STEP_ORDER, steps, strict=True):
        if not isinstance(step, dict) or set(step) != STEP_KEYS:
            raise ValueError("install step has missing or unknown keys")
        if step.get("id") != expected_id or not _safe_line(step.get("title")):
            raise ValueError("install steps have an invalid order or title")
        _require_string_array(step.get("instructions"), "step instructions")
    return contract


def render_readme_install(contract: dict[str, object]) -> str:
    """Render the agent-first Markdown install block with LF newlines."""
    _validate_loaded_contract(contract)
    lines = [
        f"# {contract['headline']}",
        "",
        f"Install the free private knowledge base: [github.com/ReturnMyTime/rmt-personal-second-brain-template]({contract['repository_url']})",
        "",
        "## Agent-first setup",
        "",
        "Copy this prompt into your AI coding agent after cloning your private repository:",
        "",
        "```text",
        *contract["agent_prompt"],
        "```",
        "",
        "### Four steps",
        "",
    ]
    for index, step in enumerate(contract["steps"], start=1):
        lines.extend([f"{index}. **{step['title']}**"])
        lines.extend(f"   {instruction}" for instruction in step["instructions"])
        lines.append("")
    lines.extend(
        [
            "### GitHub CLI prerequisite",
            "",
            "Install GitHub CLI (`gh`). Authenticate to GitHub, then confirm the active account:",
            "",
            "```sh",
            contract["gh_auth_login"],
            contract["gh_auth_status"],
            "```",
            "",
            f"[Use this template]({contract['template_url']}) and create the new repository as private.",
            "",
            "### Bootstrap commands",
            "",
            "macOS or Linux:",
            "",
            "```sh",
            contract["agent_command"],
            "```",
            "",
            "Windows PowerShell:",
            "",
            "```powershell",
            contract["windows_command"],
            "```",
            "",
            "Then verify:",
            "",
            "```sh",
            contract["verify_command"],
            "```",
            "",
            f"Expected result: `{contract['success_line']}`",
            "",
            f"Want guided practice? [Join AI Operators Academy]({contract['aoa_url']}).",
            "",
        ]
    )
    return "\n".join(lines)


def render_html_install(contract: dict[str, object]) -> str:
    """Render the same install contract as an embeddable HTML fragment."""
    _validate_loaded_contract(contract)
    escape = lambda value: html.escape(str(value), quote=True)
    lines = [
        '<section class="install" aria-labelledby="install-heading">',
        f'  <h1 id="install-heading">{escape(contract["headline"])}</h1>',
        f'  <p class="repository-cta">Install the free private knowledge base: <a href="{escape(contract["repository_url"])}">github.com/ReturnMyTime/rmt-personal-second-brain-template</a></p>',
        "  <h2>Agent-first setup</h2>",
        "  <p>Copy this prompt into your AI coding agent after cloning your private repository:</p>",
        '  <pre><code id="agent-install-prompt">',
        escape("\n".join(contract["agent_prompt"])),
        "</code></pre>",
        "  <ol>",
    ]
    for step in contract["steps"]:
        lines.append(f"    <li><strong>{escape(step['title'])}</strong><ul>")
        lines.extend(
            f"      <li>{escape(instruction)}</li>"
            for instruction in step["instructions"]
        )
        lines.append("    </ul></li>")
    lines.extend(
        [
            "  </ol>",
            "  <h2>GitHub CLI prerequisite</h2>",
            "  <p>Install GitHub CLI (<code>gh</code>). Authenticate to GitHub, then confirm the active account:</p>",
            f"  <pre><code>{escape(contract['gh_auth_login'])}\n{escape(contract['gh_auth_status'])}</code></pre>",
            f'  <p><a href="{escape(contract["template_url"])}">Use this template</a> and create the new repository as private.</p>',
            "  <h2>Bootstrap commands</h2>",
            "  <h3>macOS or Linux</h3>",
            f"  <pre><code>{escape(contract['agent_command'])}</code></pre>",
            "  <h3>Windows PowerShell</h3>",
            f"  <pre><code>{escape(contract['windows_command'])}</code></pre>",
            "  <h3>Verify</h3>",
            f"  <pre><code>{escape(contract['verify_command'])}</code></pre>",
            f"  <p>Expected result: <code>{escape(contract['success_line'])}</code></p>",
            f'  <p><a href="{escape(contract["aoa_url"])}">Join AI Operators Academy</a></p>',
            "</section>",
            "",
        ]
    )
    return "\n".join(lines)


def replace_marked_block(text: str, name: str, rendered: str) -> str:
    """Replace exactly one complete named marker pair, or fail closed."""
    if not MARKER_NAME.fullmatch(name):
        raise ValueError("invalid marker name")
    start = f"<!-- {name}:start -->"
    end = f"<!-- {name}:end -->"
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError("expected exactly one marker pair")
    start_index = text.index(start)
    end_index = text.index(end)
    if end_index < start_index or start_index + len(start) > end_index:
        raise ValueError("malformed marker pair")
    before = text[: start_index + len(start)]
    after = text[end_index:]
    body = rendered.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    return f"{before}\n{body}\n{after}"


def _validate_loaded_contract(contract: dict[str, object]) -> None:
    if not isinstance(contract, dict) or set(contract) != CONTRACT_KEYS:
        raise ValueError("render requires a validated contract shape")
    for key, value in FIXED_VALUES.items():
        if contract.get(key) != value:
            raise ValueError(f"render contract has an invalid {key}")
    _require_string_array(contract.get("agent_prompt"), "agent_prompt")
    steps = contract.get("steps")
    if not isinstance(steps, list) or [step.get("id") if isinstance(step, dict) else None for step in steps] != list(STEP_ORDER):
        raise ValueError("render contract has invalid step order")
    for step in steps:
        if set(step) != STEP_KEYS or not _safe_line(step.get("title")):
            raise ValueError("render contract has an invalid step")
        _require_string_array(step.get("instructions"), "step instructions")


def _require_string_array(value: object, label: str) -> None:
    if not isinstance(value, list) or not value or not all(_safe_line(item) for item in value):
        raise ValueError(f"{label} must be a nonempty string array")


def _safe_line(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and not any(control in value for control in RENDER_CONTROLS)
        and not any(unicodedata.category(character) == "Cc" for character in value)
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("install contract contains duplicate object keys")
        result[key] = value
    return result


def render_llms(root: Path) -> bytes:
    """Render a deterministic, metadata-only discovery index."""
    root = Path(root)
    if validate_notes(root):
        raise ValueError("governed notes do not satisfy the discovery contract")

    records: list[dict[str, str]] = []
    ids: set[str] = set()
    for path in governed_markdown(root):
        note = parse_note(path)
        note_id = note.fields.get("id")
        if not isinstance(note_id, str) or note_id in ids:
            raise ValueError("governed note identifiers are not unique")
        ids.add(note_id)
        record = {
            "id": note_id,
            "title": _discovery_value(note.fields.get("title")),
            "path": path.relative_to(root).as_posix(),
            "type": _discovery_value(note.fields.get("type")),
            "status": _discovery_value(note.fields.get("status")),
            "sensitivity": _discovery_value(note.fields.get("sensitivity")),
            "summary": _discovery_value(note.fields.get("summary")),
        }
        records.append(record)
    records.sort(key=lambda record: record["id"])
    if any(left["id"] >= right["id"] for left, right in zip(records, records[1:])):
        raise ValueError("governed note ordering is ambiguous")

    lines = [
        "# Personal Second Brain Discovery Index",
        "",
        "Generated metadata only. Note bodies and private content are excluded.",
        "",
    ]
    lines.extend(
        "- " + json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        for record in records
    )
    return ("\n".join(lines) + "\n").encode("utf-8")


def write_generated(root: Path) -> tuple[str, ...]:
    """Validate and atomically update all canonical generated artifacts."""
    root = Path(root)
    rendered = _render_targets(root)
    changed = tuple(
        sorted(
            relative
            for relative, expected in rendered.items()
            if (root / relative).read_bytes() != expected
        )
    )
    for relative in changed:
        _atomic_write_bytes(root / relative, rendered[relative])
    return changed


def rendered_targets(root: Path) -> dict[str, bytes]:
    """Return validated generated target bytes without writing."""
    return dict(_render_targets(Path(root)))


def _render_targets(root: Path) -> dict[str, bytes]:
    llms = render_llms(root)
    contract = load_install_contract(root)
    targets: dict[str, bytes] = {"llms.txt": llms}
    specifications = (
        ("README.md", render_readme_install(contract)),
        ("docs/index.html", render_html_install(contract)),
    )
    for relative, block in specifications:
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise ValueError("generated documentation target is not a regular file")
        try:
            current = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise ValueError("generated documentation target is unreadable") from error
        targets[relative] = replace_marked_block(
            current, "install:v1", block
        ).encode("utf-8")
    llms_path = root / "llms.txt"
    if llms_path.is_symlink() or not llms_path.is_file():
        raise ValueError("discovery index target is not a regular file")
    return targets


def _discovery_value(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("governed note metadata is invalid")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    mode = path.stat(follow_symlinks=False).st_mode
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(mode)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
