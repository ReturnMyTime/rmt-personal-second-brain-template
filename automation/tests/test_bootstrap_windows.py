import inspect
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from automation.brain import bootstrap_apply, bootstrap_apply_windows, windows_filesystem
from automation.brain.windows_snapshot import (
    WindowsFileState,
    read_windows_tracked_files,
    windows_file_state,
)
from automation.brain.windows_filesystem import HandleInfo
from automation.tests.test_windows_filesystem import FakeBackend, Node, directory


class WindowsBootstrapTest(unittest.TestCase):
    def test_directory_locks_ignore_mutable_metadata_for_same_handle_identity(self):
        expected = HandleInfo((17, b"root-id"), 0x10, 0, 0, 1.0, 100)
        current = HandleInfo((17, b"root-id"), 0x10, 0, 1, 2.0, 200)
        lock = SimpleNamespace(
            handle=object(),
            info=expected,
            final_path="C:\\repo",
        )
        guard = mock.Mock()
        guard.stable.return_value = True
        backend = mock.Mock()
        backend.info.return_value = current
        backend.final_path.return_value = "C:\\repo"

        self.assertTrue(
            bootstrap_apply_windows._locks_stable(
                Path("C:/repo"), guard, {".": lock}, backend
            )
        )

    def test_windows_backend_uses_no_share_delete_ctypes_locks(self):
        source = inspect.getsource(windows_filesystem)
        self.assertIn('ctypes.WinDLL("kernel32"', source)
        self.assertIn("_kernel32.CreateFileW", source)
        self.assertIn("_FILE_FLAG_OPEN_REPARSE_POINT", source)
        self.assertIn("_FILE_FLAG_BACKUP_SEMANTICS", source)
        self.assertIn("if not pin_directory:", source)
        self.assertIn("sharing |= _FILE_SHARE_DELETE", source)
        self.assertIn("change_token", source)
        self.assertIn("ticks", source)

    def test_windows_dispatch_requires_handle_backend(self):
        with mock.patch.object(bootstrap_apply.os, "name", "nt"):
            self.assertFalse(bootstrap_apply._supports_pinned_directories())

    def test_windows_file_state_uses_exact_handle_metadata(self):
        info = HandleInfo((17, b"file-id"), 0x1, 0, 42, 1.25, 12_500_000)

        self.assertEqual(
            windows_file_state(info),
            WindowsFileState((17, b"file-id"), 42, 12_500_000, True),
        )

    def test_windows_tracked_snapshot_pins_components_before_read(self):
        backend = FakeBackend(
            {
                "C:\\repo": [directory((1, 1), "C:\\repo")],
                "C:\\repo\\00-meta": [directory((1, 2), "C:\\repo\\00-meta")],
                "C:\\repo\\00-meta\\README.md": [
                    Node((1, 3), "C:\\repo\\00-meta\\README.md", data=b"safe\n")
                ],
            },
            {},
        )

        snapshot = read_windows_tracked_files(
            Path("C:/repo"), {"00-meta/README.md": 0o644}, backend
        )

        entry = snapshot["00-meta/README.md"]
        self.assertEqual((entry.data, entry.index_mode), (b"safe\n", 0o644))
        self.assertEqual(entry.state.identity, (1, 3))
        self.assertEqual(backend.reads, ["C:\\repo\\00-meta\\README.md"])
        self.assertIn("C:\\repo", backend.pins)
        self.assertIn("C:\\repo\\00-meta", backend.pins)
        self.assertEqual(len(backend.closed), 3)

    def test_windows_tracked_snapshot_never_reads_final_path_escape(self):
        backend = FakeBackend(
            {
                "C:\\repo": [directory((1, 1), "C:\\repo")],
                "C:\\repo\\00-meta": [directory((1, 2), "C:\\repo\\00-meta")],
                "C:\\repo\\00-meta\\README.md": [
                    Node((9, 9), "C:\\outside\\README.md", data=b"external")
                ],
            },
            {},
        )

        with self.assertRaises(RuntimeError):
            read_windows_tracked_files(
                Path("C:/repo"), {"00-meta/README.md": 0o644}, backend
            )

        self.assertEqual(backend.reads, [])
        self.assertEqual(len(backend.closed), 3)


if __name__ == "__main__":
    unittest.main()
