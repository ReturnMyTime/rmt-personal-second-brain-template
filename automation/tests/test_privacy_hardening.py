import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation.brain.privacy import iter_worktree_payloads, scan_private_data
from automation.brain.records import Payload


def git(
    root: Path,
    *arguments: str,
    environment: dict[str, str] | None = None,
    data: bytes | None = None,
) -> bytes:
    variables = os.environ.copy()
    if environment:
        variables.update(environment)
    return subprocess.run(
        ["git", *arguments],
        cwd=root,
        env=variables,
        input=data,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).stdout


def new_repository(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Privacy Test")
    git(root, "config", "user.email", "privacy-test")
    (root / "README.md").write_text("public fixture\n", encoding="utf-8")
    git(root, "add", "README.md")
    git(root, "commit", "-qm", "initial")


def secret_token(marker: str) -> str:
    return "gh" + "p_" + (marker * 36)


class GitIntegrityTest(unittest.TestCase):
    def test_replace_refs_fail_closed_and_original_history_is_scanned(self):
        for replacement_kind in ("commit", "tree", "blob"):
            with self.subTest(replacement_kind=replacement_kind):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    new_repository(root)
                    value = secret_token(replacement_kind[0])
                    record = root / "historical.txt"
                    record.write_text(value, encoding="utf-8")
                    git(root, "add", record.name)
                    git(root, "commit", "-qm", "sensitive record")
                    sensitive_commit = git(root, "rev-parse", "HEAD").strip().decode("ascii")
                    sensitive_tree = git(root, "rev-parse", "HEAD^{tree}").strip().decode("ascii")
                    sensitive_blob = git(root, "rev-parse", "HEAD:historical.txt").strip().decode("ascii")
                    record.unlink()
                    git(root, "add", "-u")
                    git(root, "commit", "-qm", "remove record")

                    if replacement_kind == "blob":
                        replacement = git(
                            root,
                            "hash-object",
                            "-w",
                            "--stdin",
                            data=b"safe replacement\n",
                        ).strip().decode("ascii")
                        git(root, "replace", sensitive_blob, replacement)
                    elif replacement_kind == "tree":
                        replacement = git(root, "mktree", data=b"").strip().decode("ascii")
                        git(root, "replace", sensitive_tree, replacement)
                    else:
                        tree = git(root, "mktree", data=b"").strip().decode("ascii")
                        replacement = git(
                            root,
                            "commit-tree",
                            tree,
                            data=b"safe replacement\n",
                        ).strip().decode("ascii")
                        git(root, "replace", sensitive_commit, replacement)

                    findings = scan_private_data(root)
                    triples = {(item.category, item.path, item.source) for item in findings}

                    self.assertIn(("repository-integrity", ".git/replace", "repository"), triples)
                    self.assertTrue(
                        any(
                            item.category == "credential-token"
                            and item.path == "historical.txt"
                            and item.source.startswith("history:")
                            for item in findings
                        )
                    )
                    self.assertNotIn(value, repr(findings))

    def test_grafts_shallow_alternates_and_root_mismatch_fail_closed(self):
        controls = ("grafts", "shallow", "alternates")
        for control in controls:
            with self.subTest(control=control):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    new_repository(root)
                    git_dir = root / ".git"
                    head = git(root, "rev-parse", "HEAD").strip().decode("ascii")
                    hidden_value = None
                    if control == "grafts":
                        hidden_value = secret_token("g")
                        hidden = root / "hidden-history.txt"
                        hidden.write_text(hidden_value, encoding="utf-8")
                        git(root, "add", hidden.name)
                        git(root, "commit", "-qm", "sensitive history")
                        hidden.unlink()
                        git(root, "add", "-u")
                        git(root, "commit", "-qm", "remove sensitive history")
                        head = git(root, "rev-parse", "HEAD").strip().decode("ascii")
                    paths = {
                        "grafts": git_dir / "info" / "grafts",
                        "shallow": git_dir / "shallow",
                        "alternates": git_dir / "objects" / "info" / "alternates",
                    }
                    paths[control].parent.mkdir(parents=True, exist_ok=True)
                    value = head + "\n" if control != "alternates" else "../external-objects\n"
                    paths[control].write_text(value, encoding="utf-8")

                    findings = scan_private_data(root)

                    self.assertIn(
                        ("repository-integrity", f".git/{control}", "repository"),
                        {(item.category, item.path, item.source) for item in findings},
                    )
                    if hidden_value:
                        self.assertTrue(
                            any(
                                item.category == "credential-token"
                                and item.path == "hidden-history.txt"
                                and item.source.startswith("history:")
                                for item in findings
                            )
                        )
                        self.assertNotIn(hidden_value, repr(findings))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            nested = root / "nested"
            nested.mkdir()

            findings = scan_private_data(nested, include_history=False)

            self.assertIn(
                ("repository-integrity", ".git/root", "repository"),
                {(item.category, item.path, item.source) for item in findings},
            )

    def test_ambient_index_override_cannot_hide_staged_blob(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            value = secret_token("i")
            staged = root / "staged-only.txt"
            staged.write_text(value, encoding="utf-8")
            git(root, "add", staged.name)
            staged.unlink()
            alternate_index = root / "alternate-index"
            git(
                root,
                "read-tree",
                "HEAD",
                environment={"GIT_INDEX_FILE": str(alternate_index)},
            )

            overrides = {
                "GIT_DIR": str(root / "missing-git-dir"),
                "GIT_INDEX_FILE": str(alternate_index),
                "GIT_OBJECT_DIRECTORY": str(root / "missing-objects"),
            }
            with mock.patch.dict(os.environ, overrides):
                findings = scan_private_data(root, include_history=False)

            self.assertIn(
                ("credential-token", "staged-only.txt", "index"),
                {(item.category, item.path, item.source) for item in findings},
            )
            self.assertNotIn(value, repr(findings))


class FilesystemHardeningTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX descriptor-race injection")
    def test_directory_swap_and_nested_symlink_never_read_external_target(self):
        outside_value = "outside" + "@" + "example.test"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "repository"
            root.mkdir()
            new_repository(root)
            candidate = root / "candidate"
            candidate.mkdir()
            (candidate / "safe.txt").write_text("ordinary\n", encoding="utf-8")
            outside = base / "outside"
            outside.mkdir()
            (outside / "contact.txt").write_text(outside_value, encoding="utf-8")
            real_open = os.open
            swapped = False

            def swap_before_directory_open(path, flags, *arguments, **keywords):
                nonlocal swapped
                if path == "candidate" and keywords.get("dir_fd") is not None and not swapped:
                    candidate.rename(base / "original-candidate")
                    os.symlink("../outside", candidate)
                    swapped = True
                return real_open(path, flags, *arguments, **keywords)

            with mock.patch("os.open", swap_before_directory_open):
                payloads = list(iter_worktree_payloads(root))

            self.assertTrue(swapped)
            self.assertFalse(any(item.path == "candidate/contact.txt" for item in payloads))
            self.assertNotIn(outside_value.encode("utf-8"), repr(payloads).encode("utf-8"))

            static_link = root / "static-link"
            os.symlink("../outside", static_link)
            findings = scan_private_data(root, include_history=False)
            self.assertIn(
                ("symlink", "static-link", "worktree"),
                {(item.category, item.path, item.source) for item in findings},
            )
            self.assertNotIn(outside_value, repr(findings))

    def test_sensitive_and_control_paths_are_redacted_across_snapshots(self):
        for surface in ("worktree", "index", "history"):
            with self.subTest(surface=surface):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    new_repository(root)
                    value = secret_token(surface[0])
                    relative = f"record-{value}.txt"
                    path = root / relative
                    path.write_text("ordinary\n", encoding="utf-8")
                    if surface in {"index", "history"}:
                        git(root, "add", relative)
                    if surface == "index":
                        path.unlink()
                    if surface == "history":
                        git(root, "commit", "-qm", "sensitive pathname")
                        path.unlink()
                        git(root, "add", "-u")
                        git(root, "commit", "-qm", "remove sensitive pathname")

                    findings = scan_private_data(root, include_history=surface == "history")

                    self.assertTrue(
                        any(
                            item.category == "credential-token"
                            and item.path == "<redacted-path>"
                            and (item.source == surface or surface == "history" and item.source.startswith("history:"))
                            for item in findings
                        )
                    )
                    self.assertNotIn(value, repr(findings))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            if os.name == "nt":
                backend_payloads = (
                    Payload("line\nbreak-index.txt", "index", b"ordinary\n", "100644"),
                    Payload("surrogate-\udcff.txt", "index", b"ordinary\n", "100644"),
                )

                def scan_fixture():
                    with mock.patch(
                        "automation.brain.privacy.iter_index_payloads",
                        side_effect=lambda _root: iter(backend_payloads),
                    ):
                        return scan_private_data(root, include_history=False)

            else:
                for name in ("line\nbreak.txt", "tab\tbreak.txt"):
                    (root / name).write_text("ordinary\n", encoding="utf-8")
                object_id = git(
                    root,
                    "hash-object",
                    "-w",
                    "--stdin",
                    data=b"ordinary\n",
                ).strip()
                raw_records = b"".join(
                    (
                        b"100644 " + object_id + b"\tline\nbreak-index.txt\0",
                        b"100644 " + object_id + b"\tsurrogate-\xff.txt\0",
                    )
                )
                git(root, "update-index", "-z", "--index-info", data=raw_records)

                def scan_fixture():
                    return scan_private_data(root, include_history=False)

            first = scan_fixture()
            second = scan_fixture()

            unsafe = [item for item in first if item.category == "unsafe-path"]
            expected_sources = {"index"} if os.name == "nt" else {"index", "worktree"}
            self.assertEqual(expected_sources, {item.source for item in unsafe})
            self.assertTrue(all(item.path == "<redacted-path>" for item in unsafe))
            self.assertEqual(first, second)
            self.assertNotIn("line\nbreak", repr(first))
            self.assertNotIn("tab\tbreak", repr(first))

    def test_additional_secret_shapes_fail_closed(self):
        values = {
            "private-key": "-----BEGIN " + "ENCRYPTED PRIVATE KEY-----\nmaterial",
            "dsa-private-key": "-----BEGIN " + "DSA PRIVATE KEY-----\nmaterial",
            "pgp-private-key": "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----\nmaterial",
            "lowercase-password": "service_" + "pass" + "word = do-not-publish",
            "client-secret": "client_" + "secret: do-not-publish",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            for name, value in values.items():
                (root / f"{name}.txt").write_text(value, encoding="utf-8")
            (root / "extension.pyd").write_bytes(bytes([0, 1, 2]))

            findings = scan_private_data(root, include_history=False)
            triples = {(item.category, item.path, item.source) for item in findings}

            self.assertIn(("private-key", "private-key.txt", "worktree"), triples)
            self.assertIn(("private-key", "dsa-private-key.txt", "worktree"), triples)
            self.assertIn(("private-key", "pgp-private-key.txt", "worktree"), triples)
            self.assertIn(("secret-environment", "lowercase-password.txt", "worktree"), triples)
            self.assertIn(("secret-environment", "client-secret.txt", "worktree"), triples)
            self.assertIn(("prohibited-filename", "extension.pyd", "worktree"), triples)
            for value in values.values():
                self.assertNotIn(value, repr(findings))


if __name__ == "__main__":
    unittest.main()
