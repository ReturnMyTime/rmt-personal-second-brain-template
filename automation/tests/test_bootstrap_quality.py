import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation.brain import bootstrap_apply, bootstrap_files
from automation.brain.bootstrap import (
    BootstrapRequest,
    apply_candidate,
    bootstrap,
    plan_bootstrap,
)
from automation.brain.github import CommandResult


ROOT = Path(__file__).resolve().parents[2]


class SequencedPrivateRunner:
    def __init__(
        self,
        repositories=("example/private-brain", "example/private-brain"),
        visibilities=("private", "private"),
    ):
        self.repositories = list(repositories)
        self.visibilities = list(visibilities)
        self.calls = []
        self.proof = 0

    def __call__(self, arguments, cwd):
        command = tuple(arguments)
        self.calls.append(command)
        repository = self.repositories[min(self.proof, len(self.repositories) - 1)]
        visibility = self.visibilities[min(self.proof, len(self.visibilities) - 1)]
        if command == ("git", "rev-parse", "--show-toplevel"):
            return CommandResult(0, f"{cwd}\n", "")
        if command == ("git", "remote"):
            return CommandResult(0, "origin\n", "")
        if command == ("git", "remote", "get-url", "--all", "origin"):
            return CommandResult(0, f"https://github.com/{repository}.git\n", "")
        if command == ("gh", "auth", "status", "--hostname", "github.com", "--active"):
            return CommandResult(0, "", "")
        if command[:3] == ("gh", "repo", "view"):
            self.proof += 1
            return CommandResult(
                0,
                json.dumps({"visibility": visibility, "nameWithOwner": repository}),
                "",
            )
        raise AssertionError(command)


class BootstrapQualityTest(unittest.TestCase):
    def make_repository(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name) / "brain"
        subprocess.run(
            ["git", "clone", "--quiet", "--no-hardlinks", str(ROOT), str(root)],
            check=True,
        )
        subprocess.run(
            [
                "git", "-C", str(root), "remote", "set-url", "origin",
                "https://github.com/example/private-brain.git",
            ],
            check=True,
        )
        return root

    def make_current_repository(self):
        root = self.make_repository()
        shutil.copytree(
            ROOT / "automation",
            root / "automation",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        subprocess.run(["git", "-C", str(root), "add", "automation"], check=True)
        author_email = "runtime-test" + chr(64) + "invalid.local"
        staged = subprocess.run(
            ["git", "-C", str(root), "diff", "--cached", "--quiet"],
            check=False,
        )
        if staged.returncode:
            subprocess.run(
                [
                    "git", "-C", str(root), "-c", "user.name=Runtime Test",
                    "-c", f"user.email={author_email}", "commit", "-qm",
                    "test: install current automation",
                ],
                check=True,
            )
        return root

    def filesystem_map(self, root):
        result = {}
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            metadata = path.lstat()
            if path.is_symlink():
                result[relative] = ("link", os.readlink(path))
            elif path.is_file():
                result[relative] = (
                    "file",
                    stat.S_IMODE(metadata.st_mode),
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                )
            elif path.is_dir():
                result[relative] = ("dir", stat.S_IMODE(metadata.st_mode))
        return result

    def test_assume_unchanged_edit_is_rejected(self):
        root = self.make_repository()
        before = self.filesystem_map(root)
        subprocess.run(
            ["git", "-C", str(root), "update-index", "--assume-unchanged", "AGENTS.md"],
            check=True,
        )
        (root / "AGENTS.md").write_text("runtime mutation\n", encoding="utf-8")
        mutated = self.filesystem_map(root)

        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaises(RuntimeError):
                bootstrap(
                    root,
                    BootstrapRequest("Example Person", "example-person", dry_run),
                    SequencedPrivateRunner(),
                )

        self.assertNotEqual(before, mutated)
        self.assertEqual(mutated, self.filesystem_map(root))
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    def test_private_remote_identity_must_remain_bound(self):
        root = self.make_repository()
        before = self.filesystem_map(root)
        runner = SequencedPrivateRunner(
            ("example/private-brain", "example/other-private-brain")
        )

        with self.assertRaises(RuntimeError):
            bootstrap(
                root,
                BootstrapRequest("Example Person", "example-person", True),
                runner,
            )

        self.assertEqual(10, len(runner.calls))
        self.assertEqual(before, self.filesystem_map(root))

    def test_private_remote_becoming_public_fails_before_writes(self):
        root = self.make_repository()
        before = self.filesystem_map(root)
        runner = SequencedPrivateRunner(visibilities=("private", "public"))

        with self.assertRaises(RuntimeError):
            bootstrap(
                root,
                BootstrapRequest("Example Person", "example-person"),
                runner,
            )

        self.assertEqual(10, len(runner.calls))
        self.assertEqual(before, self.filesystem_map(root))

    def test_full_privacy_rejects_untracked_email_before_dry_run(self):
        root = self.make_repository()
        email = "runtime-person" + chr(64) + "example.com"
        (root / "runtime-proof.txt").write_text(email, encoding="utf-8")
        before = self.filesystem_map(root)

        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaises(RuntimeError):
                bootstrap(
                    root,
                    BootstrapRequest("Example Person", "example-person", dry_run),
                    SequencedPrivateRunner(),
                )

        self.assertEqual(before, self.filesystem_map(root))

    def test_full_privacy_rejects_deleted_historical_email(self):
        root = self.make_repository()
        email = "historical-person" + chr(64) + "example.com"
        proof = root / "runtime-proof.txt"
        proof.write_text(email, encoding="utf-8")
        author_email = "runtime-test" + chr(64) + "invalid.local"
        subprocess.run(["git", "-C", str(root), "add", "runtime-proof.txt"], check=True)
        subprocess.run(
            [
                "git", "-C", str(root), "-c", "user.name=Runtime Test",
                "-c", f"user.email={author_email}", "commit", "-qm",
                "test: add runtime proof",
            ],
            check=True,
        )
        proof.unlink()
        subprocess.run(["git", "-C", str(root), "add", "-u"], check=True)
        subprocess.run(
            [
                "git", "-C", str(root), "-c", "user.name=Runtime Test",
                "-c", f"user.email={author_email}", "commit", "-qm",
                "test: remove runtime proof",
            ],
            check=True,
        )
        before = self.filesystem_map(root)

        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaises(RuntimeError):
                bootstrap(
                    root,
                    BootstrapRequest("Example Person", "example-person", dry_run),
                    SequencedPrivateRunner(),
                )

        self.assertEqual(before, self.filesystem_map(root))

    @unittest.skipIf(os.name == "nt", "POSIX symlink race regression")
    def test_plan_never_reads_external_after_snapshot_symlink_swap(self):
        root = self.make_repository()
        external = root.parent / "external-readme"
        marker = b"external-private-marker"
        external.write_bytes(marker)
        original = root / "README.md"
        moved = root / "README.original"
        real_snapshot = bootstrap_files.tracked_snapshot
        calls = 0

        def swap_after_snapshot(snapshot_root, guard):
            nonlocal calls
            snapshot = real_snapshot(snapshot_root, guard)
            calls += 1
            if calls == 1:
                os.replace(original, moved)
                original.symlink_to(external)
            return snapshot

        with mock.patch(
            "automation.brain.bootstrap.tracked_snapshot",
            side_effect=swap_after_snapshot,
        ), self.assertRaises(RuntimeError) as caught:
            plan_bootstrap(
                root, BootstrapRequest("Example Person", "example-person")
            )

        self.assertNotIn(marker.decode(), str(caught.exception))
        self.assertEqual(marker, external.read_bytes())

    def test_cli_and_launchers_disable_bytecode_before_project_imports(self):
        cli = (ROOT / "automation/scripts/bootstrap.py").read_text(encoding="utf-8")
        shell = (ROOT / "automation/scripts/bootstrap.sh").read_text(encoding="utf-8")
        powershell = (ROOT / "automation/scripts/bootstrap.ps1").read_text(encoding="utf-8")
        self.assertLess(cli.index("sys.dont_write_bytecode = True"), cli.index("from automation.brain"))
        self.assertIn('python3 -B', shell)
        self.assertIn('python -B', shell)
        self.assertIn("py -B", powershell)
        self.assertIn("python -B", powershell)

    def test_help_and_dry_run_leave_complete_filesystem_unchanged(self):
        root = self.make_current_repository()
        tools = root.parent / "tools"
        tools.mkdir()
        gh = tools / ("gh.cmd" if os.name == "nt" else "gh")
        if os.name == "nt":
            gh.write_text(
                "@echo off\n"
                "if \"%1 %2\"==\"auth status\" exit /b 0\n"
                "if \"%1 %2\"==\"repo view\" (\n"
                "  echo {\"visibility\":\"private\",\"nameWithOwner\":\"example/private-brain\"}\n"
                "  exit /b 0\n"
                ")\n"
                "exit /b 1\n",
                encoding="utf-8",
            )
        else:
            gh.write_text(
                "#!/bin/sh\n"
                "case \"$1 $2\" in\n"
                "  'auth status') exit 0 ;;\n"
                "  'repo view') printf '%s\\n' "
                "'{\"visibility\":\"private\",\"nameWithOwner\":\"example/private-brain\"}'; exit 0 ;;\n"
                "esac\n"
                "exit 1\n",
                encoding="utf-8",
            )
            gh.chmod(0o755)
        environment = dict(os.environ)
        environment["PATH"] = f"{tools}{os.pathsep}{environment.get('PATH', '')}"
        before = self.filesystem_map(root)

        help_result = subprocess.run(
            [sys.executable, "-B", str(root / "automation/scripts/bootstrap.py"), "--help"],
            env=environment,
            text=True,
            capture_output=True,
        )
        self.assertEqual(0, help_result.returncode, help_result.stderr)
        self.assertEqual(before, self.filesystem_map(root))
        launcher = (
            ["pwsh", "-NoProfile", "-File", str(root / "automation/scripts/bootstrap.ps1")]
            if os.name == "nt"
            else ["sh", str(root / "automation/scripts/bootstrap.sh")]
        )
        dry_result = subprocess.run(
            [
                *launcher, "--name", "Example Person", "--slug",
                "example-person", "--dry-run",
            ],
            env=environment,
            text=True,
            capture_output=True,
        )
        self.assertEqual(0, dry_result.returncode, dry_result.stderr)
        self.assertEqual(before, self.filesystem_map(root))
        self.assertFalse(list(root.rglob("__pycache__")))

    @unittest.skipIf(os.name == "nt", "POSIX transaction injection")
    def test_concurrent_edit_during_staging_is_preserved_not_overwritten(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        target = root / "00-meta/README.md"
        concurrent = target.read_bytes() + b"\nconcurrent edit\n"
        real_stage = bootstrap_apply._stage
        calls = 0

        def mutate_after_stage(pin, data, mode):
            nonlocal calls
            name = real_stage(pin, data, mode)
            calls += 1
            if calls == 1:
                target.write_bytes(concurrent)
            return name

        with mock.patch(
            "automation.brain.bootstrap_apply._stage",
            side_effect=mutate_after_stage,
        ), self.assertRaises(RuntimeError):
            apply_candidate(root, candidate)

        self.assertEqual(concurrent, target.read_bytes())
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    @unittest.skipIf(os.name == "nt", "POSIX transaction injection")
    def test_staging_fsync_failure_restores_complete_filesystem(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        before = self.filesystem_map(root)
        real_fsync = bootstrap_apply.os.fsync
        calls = 0

        def fail_first_fsync(descriptor):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("injected disk failure")
            return real_fsync(descriptor)

        with mock.patch(
            "automation.brain.bootstrap_apply.os.fsync",
            side_effect=fail_first_fsync,
        ), self.assertRaises(RuntimeError):
            apply_candidate(root, candidate)

        self.assertEqual(before, self.filesystem_map(root))
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    def test_post_apply_failure_restores_from_atomic_backups(self):
        root = self.make_repository()
        before = self.filesystem_map(root)

        with mock.patch(
            "automation.brain.bootstrap._validate_personalized_tree",
            side_effect=[[], ["injected post-apply failure"]],
        ), self.assertRaises(RuntimeError):
            bootstrap(
                root,
                BootstrapRequest("Example Person", "example-person"),
                SequencedPrivateRunner(),
            )

        self.assertEqual(before, self.filesystem_map(root))
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    @unittest.skipIf(os.name == "nt", "POSIX transaction injection")
    def test_random_temp_collision_is_bounded_and_non_destructive(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        collision = root / "00-meta/.bootstrap-collision"
        collision.write_bytes(b"preexisting")
        before = self.filesystem_map(root)

        with mock.patch(
            "automation.brain.bootstrap_apply.secrets.token_hex",
            return_value="collision",
        ), self.assertRaisesRegex(RuntimeError, r"originals restored"):
            apply_candidate(root, candidate)

        self.assertEqual(before, self.filesystem_map(root))
        self.assertEqual(b"preexisting", collision.read_bytes())
        self.assertEqual([collision], list(root.rglob(".bootstrap-*")))

    @unittest.skipIf(os.name == "nt", "POSIX transaction injection")
    def test_cleanup_failure_rolls_back_and_retries_without_temp_leaks(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        before = self.filesystem_map(root)
        real_unlink = bootstrap_apply._unlink
        calls = 0

        def fail_first_cleanup(pin, name):
            nonlocal calls
            calls += 1
            if calls == 1:
                return False
            return real_unlink(pin, name)

        with mock.patch(
            "automation.brain.bootstrap_apply._unlink",
            side_effect=fail_first_cleanup,
        ), self.assertRaises(RuntimeError):
            apply_candidate(root, candidate)

        self.assertEqual(before, self.filesystem_map(root))
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    @unittest.skipIf(os.name == "nt", "POSIX transaction injection")
    def test_directory_fsync_failure_restores_atomic_backups(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        before = self.filesystem_map(root)
        real_sync = bootstrap_apply._sync_pins
        calls = 0

        def fail_first_directory_sync(pins):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("injected directory fsync failure")
            return real_sync(pins)

        with mock.patch(
            "automation.brain.bootstrap_apply._sync_pins",
            side_effect=fail_first_directory_sync,
        ), self.assertRaises(RuntimeError):
            apply_candidate(root, candidate)

        self.assertEqual(before, self.filesystem_map(root))
        self.assertFalse(list(root.rglob(".bootstrap-*")))


if __name__ == "__main__":
    unittest.main()
