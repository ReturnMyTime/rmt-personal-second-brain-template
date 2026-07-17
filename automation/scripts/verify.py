#!/usr/bin/env python3
"""Verify the repository without changing it."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


sys.dont_write_bytecode = True
CANONICAL_SCRIPT = Path(__file__).resolve(strict=True)
CANONICAL_ROOT = CANONICAL_SCRIPT.parents[2]


def _invocation_root() -> Path:
    candidates: list[Path] = []
    supplied_worktree = os.environ.get("PWD")
    if supplied_worktree:
        candidates.append(Path(supplied_worktree))
    supplied_script = Path(__file__)
    if supplied_script.is_absolute():
        candidates.append(supplied_script.parents[2])
    for candidate in candidates:
        if not candidate.is_absolute() or ".." in candidate.parts:
            continue
        try:
            candidate_script = candidate / "automation/scripts/verify.py"
            if (
                candidate.resolve(strict=True) == CANONICAL_ROOT
                and candidate_script.resolve(strict=True) == CANONICAL_SCRIPT
            ):
                return candidate
        except (OSError, RuntimeError):
            continue
    return CANONICAL_ROOT


ROOT = _invocation_root()
sys.path.insert(0, str(ROOT))

from automation.brain.generate import FIXED_VALUES  # noqa: E402
from automation.brain.selftest import SelfTestFailure, run_self_tests  # noqa: E402
from automation.brain.verify import (  # noqa: E402
    GATE_ORDER,
    detect_repository_mode,
    verify_repository,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run read-only repository verification."
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run isolated adversarial fail-closed plants",
    )
    arguments = parser.parse_args()
    if arguments.self_test:
        try:
            caught = run_self_tests()
        except SelfTestFailure as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
        for name in caught:
            print(f"CAUGHT: {name}")
        print(f"OK: {len(caught)} adversarial self-tests caught.")
        return 0
    try:
        mode = detect_repository_mode(ROOT)
    except ValueError:
        print("ERROR: identity gate failed.", file=sys.stderr)
        return 1
    errors = verify_repository(ROOT, mode)
    if errors:
        failed = {error.split(":", 1)[0] for error in errors}
        for category in GATE_ORDER:
            if category in failed:
                print(f"ERROR: {category} gate failed.", file=sys.stderr)
        return 1
    if mode == "template":
        print("OK: template brain passes all verification gates.")
    else:
        print(FIXED_VALUES["success_line"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
