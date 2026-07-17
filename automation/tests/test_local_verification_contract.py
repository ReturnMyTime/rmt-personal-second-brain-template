import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


class LocalVerificationContractTest(unittest.TestCase):
    def test_repository_defines_no_github_actions_workflows(self):
        workflow_files = (
            sorted(
                path.relative_to(ROOT).as_posix()
                for path in WORKFLOWS.rglob("*")
                if path.is_file()
            )
            if WORKFLOWS.is_dir()
            else []
        )

        self.assertEqual([], workflow_files)


@unittest.skipUnless(os.name == "nt", "native Windows local smoke")
class NativeWindowsLocalSmokeTest(unittest.TestCase):
    def test_native_windows_traversal_and_transaction(self):
        from automation.brain.bootstrap_apply_windows import apply_windows_transaction
        from automation.brain.bootstrap_files import establish_root
        from automation.brain.windows_filesystem import iter_windows_worktree_payloads
        from automation.brain.windows_snapshot import read_windows_tracked_files

        payloads = list(iter_windows_worktree_payloads(ROOT))
        self.assertIn("README.md", {payload.path for payload in payloads})
        self.assertFalse(
            {"unsafe-traversal", "unreadable"}
            & {payload.mode for payload in payloads}
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "brain"
            target = root / "notes/record.md"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"original\n")
            originals = read_windows_tracked_files(
                root, {"notes/record.md": 0o644}
            )
            apply_windows_transaction(
                root,
                establish_root(root),
                originals,
                {"notes/record.md": b"candidate\n"},
                ("notes/record.md",),
                os.replace,
            )

            self.assertEqual(b"candidate\n", target.read_bytes())
            self.assertEqual([], list(root.rglob(".bootstrap-*")))

    def test_powershell_launcher_executes_real_python(self):
        result = subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                "automation/scripts/bootstrap.ps1",
                "--help",
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("--name", result.stdout)
        self.assertIn("--slug", result.stdout)


if __name__ == "__main__":
    unittest.main()
