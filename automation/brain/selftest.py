"""Adversarial plants proving critical gates fail closed."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from automation.brain.bootstrap_files import transactional_apply
from automation.brain.github import CommandResult, require_private_remote
from automation.brain.graph import validate_graph
from automation.brain.privacy import scan_private_data
from automation.brain.scope import validate_staged_scope


PLANT_NAMES = (
    "privacy-worktree-secret",
    "graph-dangling-link",
    "scope-outside-prefix",
    "remote-public-visibility",
    "transaction-rollback",
)


class SelfTestFailure(RuntimeError):
    """A stable, payload-free self-test failure."""


def run_self_tests() -> tuple[str, ...]:
    """Run every isolated adversarial plant and return caught plant names."""
    plants = (
        (PLANT_NAMES[0], _privacy_plant),
        (PLANT_NAMES[1], _graph_plant),
        (PLANT_NAMES[2], _scope_plant),
        (PLANT_NAMES[3], _remote_plant),
        (PLANT_NAMES[4], _transaction_plant),
    )
    caught = []
    for name, plant in plants:
        try:
            success = plant()
        except (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError):
            success = False
        if not success:
            raise SelfTestFailure(f"self-test failed: {name}")
        caught.append(name)
    return tuple(caught)


def _privacy_plant() -> bool:
    with tempfile.TemporaryDirectory(prefix="brain-selftest-privacy-") as directory:
        root = Path(directory) / "repository"
        root.mkdir()
        _initialize_repository(root)
        marker = "selftest-contact" + chr(64) + "example.invalid"
        (root / "plant.txt").write_text(marker + "\n", encoding="utf-8")
        findings = scan_private_data(root, include_history=False)
        return any(
            finding.category == "email"
            and finding.path == "plant.txt"
            and finding.source == "worktree"
            for finding in findings
        ) and marker not in repr(findings)


def _graph_plant() -> bool:
    with tempfile.TemporaryDirectory(prefix="brain-selftest-graph-") as directory:
        root = Path(directory)
        (root / "README.md").write_text(_note("root", moc=True), encoding="utf-8")
        notes = root / "notes"
        notes.mkdir()
        (notes / "plant.md").write_text(
            _note("plant", parent="root", body="Missing [[unresolved-node]].\n"),
            encoding="utf-8",
        )
        return validate_graph(root) == [
            "notes/plant.md: wikilink: unresolved-node"
        ]


def _scope_plant() -> bool:
    with tempfile.TemporaryDirectory(prefix="brain-selftest-scope-") as directory:
        root = Path(directory) / "repository"
        root.mkdir()
        meta = root / "00-meta"
        meta.mkdir()
        (meta / "agent-scopes.md").write_text(
            "<!-- agent-scopes:v1:start -->\n"
            "```agent-scopes-v1\n"
            "identity|allowed-prefixes\n"
            "agent:selftest|inbox/\n"
            "```\n"
            "<!-- agent-scopes:v1:end -->\n",
            encoding="utf-8",
        )
        _initialize_repository(root, "00-meta/agent-scopes.md")
        (root / "outside.md").write_text("outside\n", encoding="utf-8")
        _git(root, "add", "outside.md")
        return validate_staged_scope(root, "agent:selftest") == [
            "scope: staged path is outside allowed prefixes"
        ]


def _remote_plant() -> bool:
    with tempfile.TemporaryDirectory(prefix="brain-selftest-remote-") as directory:
        root = Path(directory).resolve()

        def runner(arguments: list[str], cwd: Path) -> CommandResult:
            if cwd != root:
                return CommandResult(1, "", "")
            command = tuple(arguments)
            if command == ("git", "rev-parse", "--show-toplevel"):
                return CommandResult(0, str(root) + "\n", "")
            if command == ("git", "remote"):
                return CommandResult(0, "origin\n", "")
            if command == ("git", "remote", "get-url", "--all", "origin"):
                return CommandResult(
                    0, "https://github.com/example/personal-brain.git\n", ""
                )
            if command == (
                "gh",
                "auth",
                "status",
                "--hostname",
                "github.com",
                "--active",
            ):
                return CommandResult(0, "", "")
            if command == (
                "gh",
                "repo",
                "view",
                "example/personal-brain",
                "--json",
                "visibility,nameWithOwner",
            ):
                response = json.dumps(
                    {
                        "visibility": "PUBLIC",
                        "nameWithOwner": "example/personal-brain",
                    }
                )
                return CommandResult(0, response, "")
            return CommandResult(1, "", "")

        return require_private_remote(root, runner) == [
            "github-visibility: repository is public"
        ]


def _transaction_plant() -> bool:
    with tempfile.TemporaryDirectory(prefix="brain-selftest-transaction-") as directory:
        root = Path(directory) / "repository"
        root.mkdir()
        target = root / "record.txt"
        target.write_bytes(b"original\n")
        _initialize_repository(root, "record.txt")
        calls = 0
        failure_call = 2 if os.name == "nt" else 1
        injected_failure = False

        def fail_replacement_once(source, destination) -> None:
            nonlocal calls, injected_failure
            calls += 1
            if calls == failure_call:
                injected_failure = True
                raise OSError("injected replacement failure")
            os.replace(source, destination)

        try:
            transactional_apply(
                root,
                {"record.txt": b"candidate\n"},
                ("record.txt",),
                fail_replacement_once,
            )
        except RuntimeError:
            pass
        else:
            return False
        minimum_calls = failure_call + 1 if os.name == "nt" else failure_call
        return (
            injected_failure
            and calls >= minimum_calls
            and target.read_bytes() == b"original\n"
            and not list(root.rglob(".bootstrap-*"))
        )


def _initialize_repository(root: Path, *paths: str) -> None:
    _git(root, "init", "--quiet", "--template=")
    _git(root, "config", "core.autocrlf", "false")
    _git(root, "config", "user.name", "Self Test")
    _git(root, "config", "user.email", "selftest" + chr(64) + "example.invalid")
    if not paths:
        (root / "README.txt").write_text("fixture\n", encoding="utf-8")
        paths = ("README.txt",)
    _git(root, "add", *paths)
    _git(root, "commit", "--quiet", "-m", "test fixture")


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        [
            "git",
            "--no-replace-objects",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            *arguments,
        ],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        env=_git_environment(root),
    )


def _git_environment(root: Path) -> dict[str, str]:
    keep = {
        "COMSPEC",
        "PATH",
        "PATHEXT",
        "SystemRoot",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "WINDIR",
    }
    environment = {key: value for key, value in os.environ.items() if key in keep}
    empty_home = root.absolute() / ".selftest-git-home"
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "HOME": os.fspath(empty_home),
            "XDG_CONFIG_HOME": os.fspath(empty_home),
        }
    )
    return environment


def _note(
    note_id: str,
    *,
    moc: bool = False,
    parent: str | None = None,
    body: str = "# Fixture\n",
) -> str:
    fields = [
        "---",
        f"id: {note_id}",
        "title: Fixture",
        "type: " + ("moc" if moc else "note"),
        "status: draft",
        "sensitivity: internal",
        'summary: "Self-test fixture."',
        "owner: knowledge-owner",
        "created: 2026-07-16",
        "updated: 2026-07-16",
        "tags: [fixture]",
    ]
    if parent:
        fields.append(f"parent: {parent}")
    return "\n".join((*fields, "---", "", body))
