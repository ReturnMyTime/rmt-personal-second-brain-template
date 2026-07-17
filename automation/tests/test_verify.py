import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation.brain.verify import GATE_ORDER, verify_repository


ROOT = Path(__file__).resolve().parents[2]


def repository_copy(destination):
    shutil.copytree(
        ROOT,
        destination,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
    )
    author = "test" + chr(64) + "example.invalid"
    commands = (
        ["git", "init", "--quiet"],
        ["git", "add", "."],
        [
            "git",
            "-c",
            f"user.email={author}",
            "-c",
            "user.name=Verification Test",
            "commit",
            "--quiet",
            "-m",
            "test fixture",
        ],
    )
    for command in commands:
        subprocess.run(command, cwd=destination, check=True)


def file_state(root):
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    state = {}
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        relative = raw.decode("utf-8", "strict")
        path = root / relative
        metadata = path.lstat()
        if stat.S_ISREG(metadata.st_mode):
            state[relative] = (
                stat.S_IMODE(metadata.st_mode),
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        else:
            state[relative] = (stat.S_IFMT(metadata.st_mode), None)
    return state


class RepositoryVerificationTest(unittest.TestCase):
    def test_verification_does_not_mutate_repository(self):
        fixture = ROOT / "verification-nonmutation-fixture.txt"
        fixture.write_text("neutral untracked fixture\n", encoding="utf-8")
        try:
            before = file_state(ROOT)
            errors = verify_repository(ROOT, "template")
            after = file_state(ROOT)
        finally:
            fixture.unlink()

        self.assertEqual([], errors)
        self.assertEqual(before, after)

    def test_full_template_contract(self):
        self.assertEqual(
            (
                "frontmatter",
                "graph",
                "privacy",
                "identity",
                "scopes",
                "generated",
                "install",
                "site",
                "nonmutation",
            ),
            GATE_ORDER,
        )
        self.assertEqual([], verify_repository(ROOT, "template"))
        with self.assertRaises(ValueError):
            verify_repository(ROOT, "auto")

    def test_nonmutation_detects_untracked_metadata_or_content_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "brain"
            repository_copy(root)
            fixture = root / "neutral-untracked.txt"
            fixture.write_text("neutral\n", encoding="utf-8")

            def mutate_fixture(_root):
                if os.name == "nt":
                    fixture.write_text("mutated\n", encoding="utf-8")
                else:
                    fixture.chmod(0o600)
                return []

            with mock.patch(
                "automation.brain.verify.validate_notes",
                side_effect=mutate_fixture,
            ):
                errors = verify_repository(root, "template")

            self.assertTrue(
                any(error.startswith("nonmutation:") for error in errors),
                errors,
            )

    def test_gates_run_in_fixed_order_without_short_circuiting(self):
        calls = []

        def gate(name, result):
            def run(*_args, **_kwargs):
                calls.append(name)
                return result
            return run

        finding = mock.Mock(category="test", path="neutral.txt", source="worktree")
        with (
            mock.patch("automation.brain.verify.validate_notes", gate("frontmatter", ["bad"])),
            mock.patch("automation.brain.verify.validate_graph", gate("graph", ["bad"])),
            mock.patch("automation.brain.verify.scan_private_data", gate("privacy", [finding])),
            mock.patch("automation.brain.verify.validate_template_content", gate("identity", ["bad"])),
            mock.patch("automation.brain.verify._validate_scopes", gate("scopes", ["bad"])),
            mock.patch("automation.brain.verify._validate_generated", gate("generated", ["bad"])),
            mock.patch("automation.brain.verify._validate_install", gate("install", (["bad"], {}))),
            mock.patch("automation.brain.verify.validate_site", gate("site", ["bad"])),
            mock.patch("automation.brain.verify._capture_state", side_effect=[("before", []), ("after", [])]),
        ):
            errors = verify_repository(ROOT, "template")

        self.assertEqual(list(GATE_ORDER[:-1]), calls)
        self.assertEqual(list(GATE_ORDER), [error.split(":", 1)[0] for error in errors])

    def test_drift_and_policy_failures_are_categorized_without_payloads(self):
        mutations = {
            "privacy": (
                "neutral-data.txt",
                "contact: person" + chr(64) + "example.com\n",
            ),
            "generated": ("llms.txt", "drift\n"),
            "install": ("docs/install-contract.json", "{}\n"),
            "site": ("docs/index.html", "<!doctype html>\n"),
            "scopes": (
                "00-meta/agent-scopes.md",
                (ROOT / "00-meta/agent-scopes.md").read_text(encoding="utf-8").replace(
                    "```agent-scopes-v1\nidentity|allowed-prefixes",
                    "```agent-scopes-v1\ninvalid|policy",
                ),
            ),
        }
        for category, (relative, replacement) in mutations.items():
            with self.subTest(category=category), tempfile.TemporaryDirectory() as directory:
                clone = Path(directory) / "brain"
                repository_copy(clone)
                path = clone / relative
                path.write_text(replacement, encoding="utf-8")
                if category == "scopes":
                    author = "test" + chr(64) + "example.invalid"
                    subprocess.run(["git", "add", relative], cwd=clone, check=True)
                    subprocess.run(
                        [
                            "git",
                            "-c",
                            f"user.email={author}",
                            "-c",
                            "user.name=Verification Test",
                            "commit",
                            "--quiet",
                            "-m",
                            "malformed scope fixture",
                        ],
                        cwd=clone,
                        check=True,
                    )
                errors = verify_repository(clone, "template")
                self.assertTrue(any(error.startswith(f"{category}:") for error in errors), errors)
                self.assertNotIn("private-payload-sentinel", "\n".join(errors))
                if category == "privacy":
                    self.assertNotIn(replacement.strip(), "\n".join(errors))

    def test_cli_auto_detects_template_and_creates_no_python_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            clone = Path(directory) / "brain"
            repository_copy(clone)
            for arguments in (("--help",), ()):
                result = subprocess.run(
                    [sys.executable, "automation/scripts/verify.py", *arguments],
                    cwd=clone,
                    text=True,
                    capture_output=True,
                    env={**os.environ, "PYTHONDONTWRITEBYTECODE": ""},
                )
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn(
                "OK: template brain passes all verification gates.", result.stdout
            )
            self.assertEqual([], list(clone.rglob("__pycache__")))

    def test_cli_verifies_caches_built_through_macos_tmp_alias(self):
        if not Path("/private/tmp").exists() or not os.path.samefile("/tmp", "/private/tmp"):
            self.skipTest("requires the macOS /tmp logical alias")
        with tempfile.TemporaryDirectory(prefix="verify-alias-", dir="/tmp") as directory:
            root = Path(directory) / "brain"
            repository_copy(root)
            subprocess.run(
                [sys.executable, "-m", "compileall", "-q", str(root / "automation")],
                check=True,
            )
            environment = {**os.environ, "PWD": str(root), "PYTHONDONTWRITEBYTECODE": ""}

            result = subprocess.run(
                [sys.executable, "automation/scripts/verify.py"],
                cwd=root,
                text=True,
                capture_output=True,
                env=environment,
            )

            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn("OK: template brain passes all verification gates.", result.stdout)


if __name__ == "__main__":
    unittest.main()
