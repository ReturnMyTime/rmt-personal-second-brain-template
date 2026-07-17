#!/usr/bin/env python3
"""Synchronize marked documentation blocks from docs/install-contract.json."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from automation.brain.generate import (  # noqa: E402
    load_install_contract,
    render_html_install,
    render_readme_install,
    replace_marked_block,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    arguments = parser.parse_args()
    contract = load_install_contract(ROOT)
    rendered_targets = (
        (ROOT / "README.md", render_readme_install(contract)),
        (ROOT / "docs/index.html", render_html_install(contract)),
    )
    updates: list[tuple[Path, str]] = []
    for path, rendered in rendered_targets:
        if path.is_symlink():
            raise ValueError(f"documentation target is not a regular file: {path.name}")
        if not path.exists():
            raise ValueError(f"required documentation target is missing: {path.name}")
        if not path.is_file():
            raise ValueError(f"documentation target is not a regular file: {path.name}")
        current = path.read_text(encoding="utf-8")
        expected = replace_marked_block(current, "install:v1", rendered)
        if current != expected:
            updates.append((path, expected))

    if arguments.check and updates:
        names = sorted(path.relative_to(ROOT).as_posix() for path, _ in updates)
        print("Install documentation drift: " + ", ".join(names))
        return 1
    for path, expected in updates:
        _atomic_write(path, expected)
    return 0


def _atomic_write(path: Path, text: str) -> None:
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(path.stat().st_mode)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, UnicodeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from None
