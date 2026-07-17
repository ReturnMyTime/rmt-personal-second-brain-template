import os
import subprocess
import tempfile
import time
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import mock

from automation.brain import filesystem, privacy
from automation.brain.privacy import (
    Finding,
    iter_history_payloads,
    iter_index_payloads,
    iter_worktree_payloads,
    scan_private_data,
)


def git(root: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *arguments],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def new_repository(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Privacy Test")
    git(root, "config", "user.email", "privacy" + "@" + "example.test")
    (root / "README.md").write_text("public fixture\n", encoding="utf-8")
    git(root, "add", "README.md")
    git(root, "commit", "-qm", "initial")


def prohibited_values(marker: str) -> dict[str, str]:
    return {
        "email": "reader-" + marker + "@" + "example.test",
        "credential-token": "gh" + "p_" + (marker * 36),
        "private-key": "\n".join(
            (
                "-----BEGIN " + "PRIVATE KEY-----\nmaterial-" + marker,
                "-----BEGIN " + "DSA PRIVATE KEY-----\nmaterial-" + marker,
                "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----\nmaterial-" + marker,
            )
        ),
        "government-id": "123" + "-45" + "-6789",
        "payment-card": "4111" + " 1111" + " 1111" + " 1111",
        "routing-account": "routing" + "=021000021",
        "certificate": "-----BEGIN " + "CERTIFICATE-----\nmaterial-" + marker,
        "secret-environment": "SERVICE_" + "SEC" + "RET=value-" + marker,
    }


def combined(values: dict[str, str]) -> str:
    return "\n".join(values.values())


class PrivacyScannerTest(unittest.TestCase):
    def test_pycache_children_are_scanned(self):
        planted_value = "cached" + "@" + "example.test"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            cache = root / "__pycache__"
            cache.mkdir()
            (cache / "contact.txt").write_text(planted_value, encoding="utf-8")

            findings = scan_private_data(root, include_history=False)

            self.assertIn(
                ("email", "__pycache__/contact.txt", "worktree"),
                {(item.category, item.path, item.source) for item in findings},
            )
            self.assertNotIn(planted_value, repr(findings))

    def test_adversarial_pattern_scanning_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            (root / "adversarial.txt").write_text(
                ("a" * 250_000) + "@\n" + ("9" * 250_000),
                encoding="utf-8",
            )

            started = time.monotonic()
            scan_private_data(root, include_history=False)

            self.assertLess(time.monotonic() - started, 3.0)

    def test_nul_payload_fails_closed(self):
        planted_value = "nul" + "@" + "example.test"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            (root / "ordinary.txt").write_bytes(
                planted_value.encode("utf-8") + bytes([0]) + b"tail"
            )
            (root / "runtime.exe").write_bytes(bytes([0, 1, 2]))

            findings = scan_private_data(root, include_history=False)

            self.assertIn(
                ("unsupported-binary", "ordinary.txt", "worktree"),
                {(item.category, item.path, item.source) for item in findings},
            )
            self.assertNotIn(planted_value, repr(findings))
            self.assertIn(
                ("prohibited-filename", "runtime.exe", "worktree"),
                {(item.category, item.path, item.source) for item in findings},
            )

    def test_prohibited_path_components_and_sidecars_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            (root / "raw-records").mkdir()
            (root / "raw-records" / "notes.txt").write_text("ordinary\n", encoding="utf-8")
            (root / "state.db-wal").write_bytes(b"ordinary")
            (root / "statement-of-work.md").write_text("ordinary\n", encoding="utf-8")

            findings = scan_private_data(root, include_history=False)
            triples = {(item.category, item.path, item.source) for item in findings}

            self.assertIn(("prohibited-filename", "raw-records/notes.txt", "worktree"), triples)
            self.assertIn(("prohibited-filename", "state.db-wal", "worktree"), triples)
            self.assertNotIn(
                ("prohibited-filename", "statement-of-work.md", "worktree"),
                triples,
            )

    @unittest.skipIf(os.name == "nt", "POSIX descriptor-race injection")
    def test_worktree_swap_never_reads_symlink_target(self):
        outside_value = "outside" + "@" + "example.test"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "repository"
            root.mkdir()
            new_repository(root)
            candidate = root / "candidate.txt"
            candidate.write_text("ordinary\n", encoding="utf-8")
            outside = base / "outside.txt"
            outside.write_text(outside_value, encoding="utf-8")
            real_open = os.open
            swapped = False

            def swap_before_open(path, flags, *arguments, **keywords):
                nonlocal swapped
                if path == candidate.name and keywords.get("dir_fd") is not None and not swapped:
                    candidate.unlink()
                    os.symlink("../outside.txt", candidate)
                    swapped = True
                return real_open(path, flags, *arguments, **keywords)

            with mock.patch.object(privacy.os, "open", swap_before_open):
                payloads = list(iter_worktree_payloads(root))

            payload = next(item for item in payloads if item.path == "candidate.txt")
            self.assertTrue(swapped)
            self.assertIn(payload.mode, {"symlink", "unreadable", "non-regular"})
            self.assertNotIn(outside_value.encode("utf-8"), payload.data)
            self.assertNotIn(outside_value, repr(payload))

    def test_modern_github_token_fails_closed(self):
        planted_value = "github" + "_pat_" + ("c" * 82)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            (root / "modern-token.txt").write_text(planted_value, encoding="utf-8")

            findings = scan_private_data(root, include_history=False)

            self.assertIn(
                ("credential-token", "modern-token.txt", "worktree"),
                {(item.category, item.path, item.source) for item in findings},
            )
            self.assertNotIn(planted_value, repr(findings))

    def test_private_data_plants_fail_closed(self):
        plants = prohibited_values("w")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            for category, value in plants.items():
                (root / f"{category}.txt").write_text(value, encoding="utf-8")

            findings = scan_private_data(root, include_history=False)

            categories = {finding.category for finding in findings}
            self.assertTrue(
                {
                    *plants,
                }.issubset(categories)
            )
            self.assertTrue(all(isinstance(finding, Finding) for finding in findings))
            for value in plants.values():
                self.assertNotIn(value, repr(findings))

    def test_symlink_and_snapshot_bypasses_fail_closed(self):
        staged_values = prohibited_values("s")
        target_values = prohibited_values("l")
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "repository"
            root.mkdir()
            new_repository(root)

            staged_path = root / "staged-only.txt"
            staged_path.write_text(combined(staged_values), encoding="utf-8")
            git(root, "add", staged_path.name)
            staged_path.unlink()

            commit = git(root, "rev-parse", "HEAD").stdout.strip().decode("ascii")
            git(
                root,
                "update-index",
                "--add",
                "--cacheinfo",
                f"160000,{commit},nested-repository",
            )

            target = base / "outside.txt"
            target.write_text(combined(target_values), encoding="utf-8")
            os.symlink("../outside.txt", root / "linked.txt")
            (root / ".env.local").write_text("PLACEHOLDER=value\n", encoding="utf-8")
            (root / "bad-encoding.txt").write_bytes(b"ordinary text " + bytes([255]))
            unreadable = root / "unreadable.txt"
            unreadable.write_text("ordinary\n", encoding="utf-8")

            original_read = filesystem._read_regular_at

            def controlled_read(
                name: str,
                parent_fd: int,
                metadata: os.stat_result,
            ) -> tuple[bytes, str]:
                if name == unreadable.name:
                    return b"", "unreadable"
                return original_read(name, parent_fd, metadata)

            if os.name == "nt":
                findings = scan_private_data(root, include_history=False)
            else:
                with mock.patch.object(filesystem, "_read_regular_at", controlled_read):
                    findings = scan_private_data(root, include_history=False)
            triples = {(item.category, item.path, item.source) for item in findings}

            staged_categories = {
                item.category
                for item in findings
                if item.path == "staged-only.txt" and item.source == "index"
            }
            self.assertTrue(set(staged_values).issubset(staged_categories))
            self.assertIn(("symlink", "linked.txt", "worktree"), triples)
            self.assertIn(("non-regular", "nested-repository", "index"), triples)
            self.assertIn(("prohibited-filename", ".env.local", "worktree"), triples)
            self.assertIn(("undecodable-text", "bad-encoding.txt", "worktree"), triples)
            if os.name != "nt":
                self.assertIn(("unreadable", "unreadable.txt", "worktree"), triples)
            linked_categories = {
                item.category for item in findings if item.path == "linked.txt"
            }
            self.assertEqual({"symlink"}, linked_categories)
            for value in (*staged_values.values(), *target_values.values()):
                self.assertNotIn(value, repr(findings))
            self.assertEqual(
                ["README.md", "nested-repository", "staged-only.txt"],
                [payload.path for payload in iter_index_payloads(root)],
            )
            self.assertEqual(
                sorted(
                    [payload.path for payload in iter_worktree_payloads(root)],
                    key=os.fsencode,
                ),
                [payload.path for payload in iter_worktree_payloads(root)],
            )
            payload = next(iter(iter_index_payloads(root)))
            self.assertRaises(FrozenInstanceError, setattr, payload, "mode", "changed")

    def test_reachable_history_is_scanned(self):
        historical_values = prohibited_values("h")
        unreachable_values = prohibited_values("u")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)

            historical = root / "historical.txt"
            historical.write_text(combined(historical_values), encoding="utf-8")
            git(root, "add", historical.name)
            git(root, "commit", "-qm", "add historical record")
            historical.unlink()
            git(root, "add", "-u")
            git(root, "commit", "-qm", "remove historical record")

            git(root, "checkout", "--orphan", "unreachable")
            git(root, "rm", "-qrf", ".")
            (root / "orphan.txt").write_text(combined(unreachable_values), encoding="utf-8")
            git(root, "add", "orphan.txt")
            git(root, "commit", "-qm", "unreachable record")
            git(root, "checkout", "-q", "main")

            findings = scan_private_data(root)
            history_findings = [item for item in findings if item.source.startswith("history:")]
            payloads = list(iter_history_payloads(root))

            historical_categories = {
                item.category for item in history_findings if item.path == "historical.txt"
            }
            self.assertTrue(set(historical_values).issubset(historical_categories))
            self.assertFalse(any(item.path == "orphan.txt" for item in history_findings))
            self.assertTrue(any(payload.path == "historical.txt" for payload in payloads))
            self.assertFalse(any(payload.path == "orphan.txt" for payload in payloads))
            for value in (*historical_values.values(), *unreachable_values.values()):
                self.assertNotIn(value, repr(findings))

    def test_scanner_never_echoes_match(self):
        planted_value = "owner" + "@" + "example.test"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            (root / "contact.txt").write_text(planted_value, encoding="utf-8")

            findings = scan_private_data(root, include_history=False)
            rendered = "\n".join(
                f"{item.category}:{item.path}:{item.source}" for item in findings
            )

            self.assertNotIn(planted_value, rendered)
            self.assertNotIn(planted_value, repr(findings))
            self.assertRaises(FrozenInstanceError, setattr, findings[0], "path", "changed")


if __name__ == "__main__":
    unittest.main()
