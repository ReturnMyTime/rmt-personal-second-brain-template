import hashlib
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from automation.brain import selftest


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "automation/scripts/verify.py"
PLANTS = (
    "privacy-worktree-secret",
    "graph-dangling-link",
    "scope-outside-prefix",
    "remote-public-visibility",
    "transaction-rollback",
)


def repository_state() -> tuple[bytes, tuple[tuple[str, int, str], ...]]:
    status = subprocess.run(
        ["git", "status", "--porcelain=v2", "-z", "--untracked-files=all"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    paths = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    files = []
    for raw in paths.split(b"\0"):
        if not raw:
            continue
        relative = raw.decode("utf-8", "strict")
        path = ROOT / relative
        metadata = path.lstat()
        if stat.S_ISREG(metadata.st_mode):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            digest = "non-regular"
        files.append((relative, stat.S_IMODE(metadata.st_mode), digest))
    return status, tuple(files)


class AdversarialSelfTestContractTest(unittest.TestCase):
    def test_pre_transaction_failure_is_not_rollback_proof(self):
        with mock.patch.object(
            selftest,
            "transactional_apply",
            side_effect=RuntimeError("transaction never started"),
        ):
            self.assertFalse(selftest._transaction_plant())

    def test_selftest_isolates_ambient_git_configuration(self):
        environment = {
            **os.environ,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "commit.gpgsign",
            "GIT_CONFIG_VALUE_0": "true",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

        result = subprocess.run(
            [sys.executable, str(CLI), "--self-test"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            env=environment,
        )

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("OK: 5 adversarial self-tests caught.", result.stdout)

    def test_selftest_runs_every_adversarial_contract(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "--self-test"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        for plant in PLANTS:
            self.assertIn(f"CAUGHT: {plant}", result.stdout)
        self.assertIn("OK: 5 adversarial self-tests caught.", result.stdout)

    def test_selftest_does_not_mutate_repository(self):
        before = repository_state()

        result = subprocess.run(
            [sys.executable, str(CLI), "--self-test"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(before, repository_state())


if __name__ == "__main__":
    unittest.main()
