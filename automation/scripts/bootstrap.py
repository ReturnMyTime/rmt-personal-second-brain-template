#!/usr/bin/env python3
"""Command-line entry point for one-time private-brain personalization."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from automation.brain.bootstrap import (  # noqa: E402
    BootstrapFailure,
    BootstrapRequest,
    bootstrap,
)


FAILURE_MESSAGES = {
    "github-cli-unavailable": (
        "ERROR: GitHub CLI unavailable. Install gh, then run "
        "'gh auth login' and 'gh auth status'."
    ),
    "github-authentication-required": (
        "ERROR: GitHub authentication required. Run 'gh auth login', "
        "then 'gh auth status'."
    ),
    "private-remote-gate": (
        "ERROR: private GitHub remote gate failed. Confirm origin points "
        "to your private GitHub repository."
    ),
}


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print("ERROR: invalid bootstrap arguments.", file=sys.stderr)
        raise SystemExit(2)


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error("duplicate option")
        setattr(namespace, self.dest, values)


class OnceTrue(argparse.Action):
    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, False):
            parser.error("duplicate option")
        setattr(namespace, self.dest, True)


def main(arguments=None) -> int:
    parser = SafeParser(
        description="Personalize a private second-brain template once.",
        allow_abbrev=False,
    )
    parser.add_argument("--name", required=True, action=Once, default=None)
    parser.add_argument("--slug", required=True, action=Once, default=None)
    parser.add_argument("--dry-run", action=OnceTrue, default=False)
    options = parser.parse_args(arguments)
    try:
        result = bootstrap(
            ROOT,
            BootstrapRequest(options.name, options.slug, options.dry_run),
        )
    except BootstrapFailure as error:
        print(FAILURE_MESSAGES[error.category], file=sys.stderr)
        return 1
    except (OSError, RuntimeError, UnicodeError, ValueError):
        print(
            "ERROR: repository safety gate failed. Review prerequisites and "
            "rerun verification.",
            file=sys.stderr,
        )
        return 1
    label = "PLANNED" if options.dry_run else "CHANGED"
    for relative in result.changed:
        print(f"{label}: {relative}")
    for message in result.messages:
        print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
