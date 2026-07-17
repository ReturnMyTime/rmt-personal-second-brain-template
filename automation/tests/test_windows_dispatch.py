import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from automation.brain import filesystem
from automation.brain.records import Payload


class WindowsDispatchTest(unittest.TestCase):
    def test_windows_module_is_import_safe(self):
        try:
            module = importlib.import_module("automation.brain.windows_filesystem")
        except ModuleNotFoundError:
            module = None

        self.assertIsNotNone(module)

    def test_windows_dispatch_enumerates_ordinary_payloads(self):
        module = types.ModuleType("automation.brain.windows_filesystem")
        module.iter_windows_worktree_payloads = lambda root: iter(
            [Payload("ordinary.txt", "worktree", b"ordinary\n", "file")]
        )
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(
                sys.modules,
                {"automation.brain.windows_filesystem": module},
            ), mock.patch.object(filesystem, "_WINDOWS", True, create=True):
                payloads = list(filesystem.iter_worktree_payloads(Path(directory)))

        self.assertEqual(
            payloads,
            [Payload("ordinary.txt", "worktree", b"ordinary\n", "file")],
        )


if __name__ == "__main__":
    unittest.main()
