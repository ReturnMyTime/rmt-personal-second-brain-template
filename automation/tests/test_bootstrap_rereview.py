import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation.brain import bootstrap_apply, bootstrap_files
from automation.brain.bootstrap import BootstrapRequest, apply_candidate, plan_bootstrap
from automation.brain.bootstrap_files import establish_root, tracked_snapshot


ROOT = Path(__file__).resolve().parents[2]


class BootstrapRereviewTest(unittest.TestCase):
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
        return root

    def target_state(self, root, paths):
        return {
            relative: (
                (root / relative).read_bytes(),
                (root / relative).stat(follow_symlinks=False).st_mode,
            )
            for relative in paths
        }

    @unittest.skipIf(os.name == "nt", "POSIX transaction injection")
    def test_first_backup_read_failure_restores_originals_without_leaks(self):
        root = self.make_repository()
        candidate = plan_bootstrap(
            root, BootstrapRequest("Example Person", "example-person")
        )
        before = self.target_state(root, candidate)
        real_read = bootstrap_apply._read
        failed = False

        def fail_first_backup_read(pin, name):
            nonlocal failed
            if not failed and name.startswith(".bootstrap-backup-"):
                failed = True
                raise OSError("injected backup read failure")
            return real_read(pin, name)

        with mock.patch(
            "automation.brain.bootstrap_apply._read",
            side_effect=fail_first_backup_read,
        ), self.assertRaisesRegex(RuntimeError, r"originals restored"):
            apply_candidate(root, candidate)

        self.assertTrue(failed)
        self.assertEqual(before, self.target_state(root, candidate))
        self.assertFalse(list(root.rglob(".bootstrap-*")))

    def test_assume_unchanged_and_skip_worktree_eol_edits_are_dirty(self):
        cases = (
            ("--assume-unchanged", b"\r\n"),
            ("--skip-worktree", b"\r"),
        )
        for flag, newline in cases:
            with self.subTest(flag=flag):
                root = self.make_repository()
                path = root / "AGENTS.md"
                path.write_bytes(path.read_bytes().replace(b"\n", newline, 1))
                subprocess.run(
                    ["git", "-C", str(root), "update-index", flag, "AGENTS.md"],
                    check=True,
                )

                with self.assertRaisesRegex(
                    RuntimeError, r"worktree bytes differ from index"
                ):
                    tracked_snapshot(root, establish_root(root))

    @unittest.skipIf(os.name == "nt", "POSIX descriptor-race regression")
    def test_parent_pivot_during_snapshot_never_reads_external_target(self):
        root = self.make_repository()
        original = root / "00-meta"
        moved = root / "00-meta-original"
        external = root.parent / "external"
        external.mkdir()
        marker = b"external-marker"
        (external / "README.md").write_bytes(marker)
        pivoted = False

        def pivot(relative, component):
            nonlocal pivoted
            if not pivoted and relative == "00-meta/README.md":
                pivoted = True
                os.replace(original, moved)
                original.symlink_to(external, target_is_directory=True)

        with mock.patch.object(
            bootstrap_files,
            "_snapshot_component_hook",
            pivot,
            create=True,
        ), self.assertRaises(RuntimeError):
            tracked_snapshot(root, establish_root(root))

        self.assertTrue(pivoted)
        self.assertEqual(marker, (external / "README.md").read_bytes())
        self.assertFalse(list(external.glob(".bootstrap-*")))


if __name__ == "__main__":
    unittest.main()
