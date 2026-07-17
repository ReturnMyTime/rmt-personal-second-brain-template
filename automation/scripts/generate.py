#!/usr/bin/env python3
"""Generate deterministic repository discovery and documentation artifacts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from automation.brain.generate import write_generated  # noqa: E402


def main() -> int:
    argparse.ArgumentParser(
        description="Generate deterministic repository artifacts."
    ).parse_args()
    changed = write_generated(ROOT)
    if changed:
        print("Updated generated artifacts: " + ", ".join(changed))
    else:
        print("Generated artifacts are current.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, UnicodeError, ValueError):
        print("ERROR: generation failed validation.", file=sys.stderr)
        raise SystemExit(1) from None
