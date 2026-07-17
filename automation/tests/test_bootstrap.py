import hashlib
import inspect
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation.brain import bootstrap_apply
from automation.brain import bootstrap as bootstrap_module
from automation.brain.bootstrap import (
    BootstrapRequest,
    BootstrapResult,
    apply_candidate,
    bootstrap,
    plan_bootstrap,
    validate_candidate,
)
from automation.brain.github import CommandResult


ROOT = Path(__file__).resolve().parents[2]
SUCCESS = "OK: personalized private brain passes all verification gates."


class PrivateRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, arguments, cwd):
        self.calls.append((tuple(arguments), cwd))
        command = tuple(arguments)
        if command == ("git", "rev-parse", "--show-toplevel"):
            return CommandResult(0, f"{cwd}\n", "")
        if command == ("git", "remote"):
            return CommandResult(0, "origin\n", "")
        if command == ("git", "remote", "get-url", "--all", "origin"):
            return CommandResult(
                0, "https://github.com/example/private-brain.git\n", ""
            )
        if command == (
            "gh", "auth", "status", "--hostname", "github.com", "--active"
        ):
            return CommandResult(0, "", "")
        if command == (
            "gh", "repo", "view", "example/private-brain", "--json",
            "visibility,nameWithOwner",
        ):
            payload = {"visibility": "PRIVATE", "nameWithOwner": "example/private-brain"}
            return CommandResult(0, json.dumps(payload), "")
        raise AssertionError(f"unexpected command shape: {command!r}")


class BootstrapTest(unittest.TestCase):
    def make_repository(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name) / "brain"
        subprocess.run(
            [
                "git", "-c", "maintenance.auto=false", "clone", "--quiet",
                "--no-hardlinks", str(ROOT), str(root),
            ],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "maintenance.auto", "false"],
            check=True,
        )
        subprocess.run(
            [
                "git", "-C", str(root), "remote", "set-url", "origin",
                "https://github.com/example/private-brain.git",
            ],
            check=True,
        )
        self.assertEqual(b"", subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain=v1", "-z"]
        ))
        return root

    def tracked_sha_map(self, root):
        names = subprocess.check_output(
            ["git", "-C", str(root), "ls-files", "-z"]
        ).split(b"\0")
        return {
            os.fsdecode(name): hashlib.sha256(root.joinpath(os.fsdecode(name)).read_bytes()).hexdigest()
            for name in names if name
        }

    def tracked_mode_map(self, root):
        names = subprocess.check_output(
            ["git", "-C", str(root), "ls-files", "-z"]
        ).split(b"\0")
        return {
            os.fsdecode(name): stat.S_IMODE(
                root.joinpath(os.fsdecode(name)).stat(follow_symlinks=False).st_mode
            )
            for name in names
            if name
        }

    def tree_byte_mode_map(self, root):
        return {
            path.relative_to(root).as_posix(): (
                hashlib.sha256(path.read_bytes()).hexdigest(),
                stat.S_IMODE(path.stat(follow_symlinks=False).st_mode),
            )
            for path in sorted(root.rglob("*"))
            if path.is_file() and not path.is_symlink()
        }

    def test_bootstrap_accepts_only_name_and_slug(self):
        self.assertEqual(
            ["name", "slug", "dry_run"],
            [field.name for field in BootstrapRequest.__dataclass_fields__.values()],
        )
        self.assertEqual(
            ["changed", "messages"],
            [field.name for field in BootstrapResult.__dataclass_fields__.values()],
        )
        self.assertEqual(
            ["root", "request"],
            list(inspect.signature(plan_bootstrap).parameters),
        )
        root = self.make_repository()
        before = self.tracked_sha_map(root)
        runner = PrivateRunner()

        result = bootstrap(
            root,
            BootstrapRequest("Example Person", "example-person", dry_run=True),
            runner,
        )

        self.assertTrue(result.changed)
        self.assertEqual(tuple(sorted(result.changed)), result.changed)
        self.assertNotIn(SUCCESS, result.messages)
        self.assertEqual(before, self.tracked_sha_map(root))
        allowed = {"git", "gh"}
        forbidden = {"add", "commit", "push", "api", "edit", "create"}
        for command, _ in runner.calls:
            self.assertIn(command[0], allowed)
            self.assertTrue(forbidden.isdisjoint(command))

        invalid = (
            BootstrapRequest(" Example Person", "example-person"),
            BootstrapRequest("Example Person ", "example-person"),
            BootstrapRequest("", "example-person"),
            BootstrapRequest("Example\nPerson", "example-person"),
            BootstrapRequest("Example `Person`", "example-person"),
            BootstrapRequest(".", "example-person"),
            BootstrapRequest("__PERSON_NAME__", "example-person"),
            BootstrapRequest("Example Person", "Example-Person"),
            BootstrapRequest("Example Person", "example--person"),
            BootstrapRequest("Example Person", "../example-person"),
            BootstrapRequest("Example Person", "-example-person"),
        )
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                plan_bootstrap(root, request)

    def test_private_remote_failures_have_stable_actionable_categories(self):
        root = self.make_repository()

        class RemoteFailureRunner(PrivateRunner):
            def __init__(self, failure):
                super().__init__()
                self.failure = failure

            def __call__(self, arguments, cwd):
                command = tuple(arguments)
                if command == (
                    "gh", "auth", "status", "--hostname", "github.com", "--active"
                ):
                    if self.failure == "github-cli-unavailable":
                        return CommandResult(127, "private output", "private error")
                    if self.failure == "github-authentication-required":
                        return CommandResult(1, "private output", "private error")
                if (
                    command[:3] == ("gh", "repo", "view")
                    and self.failure == "private-remote-gate"
                ):
                    return CommandResult(
                        0,
                        json.dumps(
                            {
                                "visibility": "public",
                                "nameWithOwner": "example/private-brain",
                            }
                        ),
                        "",
                    )
                return super().__call__(arguments, cwd)

        for category in (
            "github-cli-unavailable",
            "github-authentication-required",
            "private-remote-gate",
        ):
            with self.subTest(category=category), self.assertRaises(
                RuntimeError
            ) as caught:
                bootstrap(
                    root,
                    BootstrapRequest("Example Person", "example-person", True),
                    RemoteFailureRunner(category),
                )
            self.assertIsInstance(caught.exception, bootstrap_module.BootstrapFailure)
            self.assertEqual(category, caught.exception.category)
            self.assertNotIn("private output", str(caught.exception))
            self.assertNotIn("private error", str(caught.exception))

    def test_bootstrap_candidate_failure_preserves_originals(self):
        root = self.make_repository()
        before = self.tracked_sha_map(root)
        runner = PrivateRunner()

        with mock.patch(
            "automation.brain.bootstrap.validate_candidate",
            return_value=["candidate-validation: injected failure"],
        ), self.assertRaises(RuntimeError):
            bootstrap(root, BootstrapRequest("Example Person", "example-person"), runner)

        self.assertEqual(before, self.tracked_sha_map(root))
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    def test_bootstrap_apply_failure_restores_originals(self):
        root = self.make_repository()
        request = BootstrapRequest("Example Person", "example-person")
        candidate = plan_bootstrap(root, request)
        self.assertEqual([], validate_candidate(root, candidate))
        before = self.tracked_sha_map(root)
        modes_before = self.tracked_mode_map(root)
        calls = 0

        def fail_second_replace(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected replacement failure")
            os.replace(source, destination)

        with self.assertRaises(RuntimeError):
            apply_candidate(root, candidate, replace=fail_second_replace)

        self.assertEqual(before, self.tracked_sha_map(root))
        self.assertEqual(modes_before, self.tracked_mode_map(root))
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    @unittest.skipIf(os.name == "nt", "POSIX pinned-directory regression")
    def test_bootstrap_parent_pivot_is_confined(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        original_parent = root / "00-meta"
        pinned_parent = root / "00-meta-original"
        external = root.parent / "external"
        external.mkdir()
        external_before = self.tree_byte_mode_map(external)
        original_before = self.tree_byte_mode_map(original_parent)

        def pivot_parent_then_fail(source, destination):
            os.replace(original_parent, pinned_parent)
            original_parent.symlink_to(external, target_is_directory=True)
            raise OSError("injected parent pivot")

        with self.assertRaisesRegex(
            RuntimeError,
            r"^apply: confinement failed; originals restored in pinned directories$",
        ):
            apply_candidate(root, candidate, replace=pivot_parent_then_fail)

        self.assertEqual(external_before, self.tree_byte_mode_map(external))
        self.assertFalse((external / "README.md").exists())
        self.assertFalse(list(external.glob(".bootstrap-*")))
        self.assertEqual(original_before, self.tree_byte_mode_map(pinned_parent))
        self.assertFalse(list(pinned_parent.glob(".bootstrap-*")))
        self.assertFalse(list(root.parent.rglob(".bootstrap-*")))

    @unittest.skipIf(os.name == "nt", "POSIX pinned-directory regression")
    def test_bootstrap_parent_pivot_after_replace_rolls_back_in_pinned_parent(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        original_parent = root / "00-meta"
        pinned_parent = root / "00-meta-original"
        external = root.parent / "external"
        external.mkdir()
        external_before = self.tree_byte_mode_map(external)
        original_before = self.tree_byte_mode_map(original_parent)
        calls = 0

        def replace_then_pivot(source, destination):
            nonlocal calls
            calls += 1
            os.replace(source, destination)
            if calls == 1:
                os.replace(original_parent, pinned_parent)
                original_parent.symlink_to(external, target_is_directory=True)

        with self.assertRaisesRegex(RuntimeError, r"^apply: confinement failed"):
            apply_candidate(root, candidate, replace=replace_then_pivot)

        self.assertEqual(external_before, self.tree_byte_mode_map(external))
        self.assertEqual(original_before, self.tree_byte_mode_map(pinned_parent))
        self.assertFalse(list(external.glob(".bootstrap-*")))
        self.assertFalse(list(pinned_parent.glob(".bootstrap-*")))
        self.assertFalse(list(root.parent.rglob(".bootstrap-*")))

    @unittest.skipIf(os.name == "nt", "POSIX pinned-directory regression")
    def test_bootstrap_parent_pivot_during_cleanup_stays_confined(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        original_parent = root / "00-meta"
        pinned_parent = root / "00-meta-original"
        external = root.parent / "external"
        external.mkdir()
        external_before = self.tree_byte_mode_map(external)
        original_before = self.tree_byte_mode_map(original_parent)
        original_unlink = bootstrap_apply._unlink
        pivoted = False

        def pivot_during_cleanup(pin, name):
            nonlocal pivoted
            if not pivoted and pin.relative == "00-meta":
                pivoted = True
                os.replace(original_parent, pinned_parent)
                original_parent.symlink_to(external, target_is_directory=True)
            return original_unlink(pin, name)

        with mock.patch(
            "automation.brain.bootstrap_apply._unlink",
            side_effect=pivot_during_cleanup,
        ), self.assertRaisesRegex(RuntimeError, r"^apply: confinement failed"):
            apply_candidate(
                root,
                candidate,
                replace=lambda source, destination: (_ for _ in ()).throw(
                    OSError("injected replace failure")
                ),
            )

        self.assertTrue(pivoted)
        self.assertEqual(external_before, self.tree_byte_mode_map(external))
        self.assertEqual(original_before, self.tree_byte_mode_map(pinned_parent))
        self.assertFalse(list(external.glob(".bootstrap-*")))
        self.assertFalse(list(pinned_parent.glob(".bootstrap-*")))
        self.assertFalse(list(root.parent.rglob(".bootstrap-*")))

    def test_second_bootstrap_is_refused(self):
        root = self.make_repository()
        runner = PrivateRunner()
        request = BootstrapRequest("Example Person", "example-person")

        result = bootstrap(root, request, runner)

        self.assertIn(SUCCESS, result.messages)
        for relative in result.changed:
            text = (root / relative).read_text(encoding="utf-8")
            self.assertNotIn("__PERSON_NAME__", text)
            self.assertNotIn("__BRAIN_SLUG__", text)
            self.assertNotIn(
                "Template state: no active personal content is stored here.", text
            )
        with self.assertRaises(RuntimeError):
            bootstrap(root, request, PrivateRunner())


if __name__ == "__main__":
    unittest.main()
