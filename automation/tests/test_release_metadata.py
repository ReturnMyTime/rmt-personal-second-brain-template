from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

from automation.brain.release_hygiene import scan_private_source_markers


def git(root: Path, *arguments: str, data: bytes | None = None) -> bytes:
    address = "release-metadata" + chr(64) + "example.invalid"
    result = subprocess.run(
        [
            "git",
            "--no-replace-objects",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            f"user.email={address}",
            "-c",
            "user.name=Release Metadata",
            *arguments,
        ],
        cwd=root,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        input=data,
        check=True,
        capture_output=True,
    )
    return result.stdout


def initialize(root: Path) -> None:
    root.mkdir()
    git(root, "init", "--quiet", "--template=", "-b", "main")
    (root / "README.txt").write_text("synthetic fixture\n", encoding="utf-8")
    git(root, "add", "README.txt")
    git(root, "commit", "--quiet", "-m", "initial fixture")


def denylist(base: Path, marker: str) -> Path:
    path = base / "external-denylist.txt"
    path.write_text(marker + "\n", encoding="utf-8")
    return path


def store_object(root: Path, kind: str, data: bytes) -> str:
    return git(
        root,
        "hash-object",
        "--literally",
        "-t",
        kind,
        "-w",
        "--stdin",
        data=data,
    ).strip().decode("ascii")


class ReleaseMetadataTest(unittest.TestCase):
    def test_commit_message_only_marker_is_scanned_without_disclosure(self):
        with tempfile.TemporaryDirectory(prefix="release-commit-message-") as directory:
            base = Path(directory)
            root = base / "repository"
            initialize(root)
            marker = f"marker-{uuid.uuid4().hex}"
            tree = git(root, "rev-parse", "HEAD^{tree}").strip()
            address = "release-metadata" + chr(64) + "example.invalid"
            raw = (
                b"tree " + tree + b"\n"
                + f"author Release Metadata <{address}> 1 +0000\n".encode()
                + f"committer Release Metadata <{address}> 1 +0000\n".encode()
                + b"\n"
                + marker.encode()
                + b"\n"
            )
            commit = store_object(root, "commit", raw)
            git(root, "update-ref", "refs/heads/message-ref", commit)

            findings = scan_private_source_markers(root, denylist(base, marker))

            self.assertEqual(["history-metadata:marker"], findings)
            self.assertNotIn(marker, repr(findings))

    def test_annotated_tag_message_only_marker_is_scanned_without_disclosure(self):
        with tempfile.TemporaryDirectory(prefix="release-tag-message-") as directory:
            base = Path(directory)
            root = base / "repository"
            initialize(root)
            marker = f"marker-{uuid.uuid4().hex}"
            target = git(root, "rev-parse", "HEAD").strip()
            address = "release-metadata" + chr(64) + "example.invalid"
            raw = (
                b"object " + target + b"\n"
                + b"type commit\n"
                + b"tag synthetic-release\n"
                + f"tagger Release Metadata <{address}> 1 +0000\n".encode()
                + b"\n"
                + marker.encode()
                + b"\n"
            )
            tag = store_object(root, "tag", raw)
            git(root, "update-ref", "refs/tags/synthetic-release", tag)

            findings = scan_private_source_markers(root, denylist(base, marker))

            self.assertEqual(["history-metadata:marker"], findings)
            self.assertNotIn(marker, repr(findings))

    def test_invalid_reachable_tag_fails_closed_without_disclosure(self):
        with tempfile.TemporaryDirectory(prefix="release-invalid-tag-") as directory:
            base = Path(directory)
            root = base / "repository"
            initialize(root)
            marker = f"marker-{uuid.uuid4().hex}"
            target = git(root, "rev-parse", "HEAD").strip()
            raw = b"object " + target + b"\ntype commit\ntag invalid\n\ninvalid tag\n"
            tag = store_object(root, "tag", raw)
            git(root, "update-ref", "refs/tags/invalid", tag)

            findings = scan_private_source_markers(root, denylist(base, marker))

            self.assertEqual(["history-metadata:enumeration-error"], findings)
            self.assertNotIn(marker, repr(findings))

    def test_oversized_reachable_tag_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="release-oversized-tag-") as directory:
            base = Path(directory)
            root = base / "repository"
            initialize(root)
            marker = f"marker-{uuid.uuid4().hex}"
            target = git(root, "rev-parse", "HEAD").strip()
            address = "release-metadata" + chr(64) + "example.invalid"
            header = (
                b"object " + target + b"\n"
                + b"type commit\n"
                + b"tag oversized\n"
                + f"tagger Release Metadata <{address}> 1 +0000\n\n".encode()
            )
            tag = store_object(root, "tag", header + b"x" * (1024 * 1024 + 1))
            git(root, "update-ref", "refs/tags/oversized", tag)

            self.assertEqual(
                ["history-metadata:enumeration-error"],
                scan_private_source_markers(root, denylist(base, marker)),
            )


if __name__ == "__main__":
    unittest.main()
