from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
import unittest
import uuid
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from automation.brain.release_hygiene import (
    DenylistError,
    scan_private_source_markers,
)
from automation.brain.scope import parse_scope_policy
from automation.brain.selftest import PLANT_NAMES, run_self_tests
from automation.brain.verify import verify_repository
from automation.tests.test_repository_contract import EXPECTED_MIT_LICENSE


ROOT = Path(__file__).resolve().parents[2]
DENYLIST_VARIABLE = "PRIVATE_SOURCE_DENYLIST"
AOA_URL = "https://aoa.community/"
REPOSITORY_URL = "https://github.com/ReturnMyTime/rmt-personal-second-brain-template"
STALE_AOA_URL = "".join(
    (
        "https://www.",
        "skool.com/aioperatoracademy",
        "?utm_source=github",
        "&utm_medium=template",
        "&utm_campaign=personal-second-brain",
    )
)
EXPECTED_DOMAINS = tuple(
    "00-meta 01-self 02-family-household 03-health-wellness 04-wealth-family-office "
    "05-home-assets 06-relationships-community 07-business-portfolio "
    "08-career-personal-brand 09-lifestyle-experiences 10-learning-knowledge "
    "11-administration-readiness 12-integrations".split()
)
class _LinkCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "a":
            return
        href = dict(attrs).get("href")
        if href is not None:
            self.links.add(href)


def release_acceptance_errors(root: Path) -> list[str]:
    errors = [f"verification:{error}" for error in verify_repository(root, "template")]

    try:
        if run_self_tests() != PLANT_NAMES:
            errors.append("selftest: incomplete adversarial coverage")
    except (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError):
        errors.append("selftest: acceptance gate failed")

    numbered = []
    try:
        for path in root.iterdir():
            metadata = path.lstat()
            if re.fullmatch(r"\d\d-[a-z0-9-]+", path.name) and stat.S_ISDIR(metadata.st_mode):
                numbered.append(path.name)
    except OSError:
        errors.append("tree: numbered domains are unreadable")
    if tuple(sorted(numbered)) != EXPECTED_DOMAINS:
        errors.append("tree: exact thirteen-domain spine required")

    try:
        if (root / "LICENSE").read_text(encoding="utf-8").strip() != EXPECTED_MIT_LICENSE:
            errors.append("license: exact MIT license required")
    except (OSError, UnicodeError):
        errors.append("license: exact MIT license required")

    try:
        policy = (root / "00-meta/agent-scopes.md").read_text(encoding="utf-8")
        if parse_scope_policy(policy) != {}:
            errors.append("agents: template roster must be empty")
    except (OSError, UnicodeError, ValueError):
        errors.append("agents: template roster must be empty")

    try:
        readme = (root / "README.md").read_text(encoding="utf-8")
        page = (root / "docs/index.html").read_text(encoding="utf-8")
        links = _LinkCollector()
        links.feed(page)
        if AOA_URL not in readme or AOA_URL not in links.links:
            errors.append("cta: AI Operators Academy route required")
        if REPOSITORY_URL not in readme or REPOSITORY_URL not in links.links:
            errors.append("cta: repository homepage link required")
    except (OSError, UnicodeError):
        errors.append("cta: AI Operators Academy route required")
        errors.append("cta: repository homepage link required")

    stale_scan = _git(
        root,
        "grep",
        "-F",
        "-q",
        "-e",
        STALE_AOA_URL,
        "--",
        ".",
    )
    if stale_scan.returncode != 1:
        errors.append("cta: stale AI Operators Academy route prohibited")

    if _git(root, "check-ignore", "-q", "docs/superpowers/probe.md").returncode:
        errors.append("hygiene: docs/superpowers must be ignored")
    tracked = _git(root, "ls-files", "-z", "--", "docs/superpowers")
    history = _git(root, "log", "--format=%H", "--all", "--", "docs/superpowers")
    if tracked.returncode or tracked.stdout or history.returncode or history.stdout:
        errors.append("hygiene: docs/superpowers must be absent")
    return errors


def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    keep = {"PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR"}
    environment = {key: value for key, value in os.environ.items() if key in keep}
    empty_home = root.absolute() / ".release-git-home"
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "HOME": os.fspath(empty_home),
            "XDG_CONFIG_HOME": os.fspath(empty_home),
        }
    )
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", os.fspath(root), *arguments],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return subprocess.CompletedProcess([], 2, b"", b"")


def _initialize_repository(root: Path) -> None:
    root.mkdir()
    _fixture_git(root, "init", "--quiet", "--template=", "-b", "main")
    (root / "README.txt").write_text("synthetic fixture\n", encoding="utf-8")
    _fixture_git(root, "add", "README.txt")
    _fixture_git(root, "commit", "--quiet", "-m", "initial fixture")


def _fixture_git(root: Path, *arguments: str, data: bytes | None = None) -> bytes:
    author = "release-test" + chr(64) + "example.invalid"
    result = subprocess.run(
        [
            "git",
            "--no-replace-objects",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            f"user.email={author}",
            "-c",
            "user.name=Release Test",
            *arguments,
        ],
        cwd=root,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        input=data,
        check=True,
        capture_output=True,
    )
    return result.stdout


class ReleaseAcceptanceTest(unittest.TestCase):
    def test_public_tree_has_no_private_source_markers(self):
        denylist = os.environ.get(DENYLIST_VARIABLE)
        if denylist is None:
            self.skipTest("external private-source denylist not provided")

        self.assertEqual([], scan_private_source_markers(ROOT, Path(denylist)))

    def test_release_acceptance_contract(self):
        self.assertEqual([], release_acceptance_errors(ROOT))

    def test_release_acceptance_rejects_stale_academy_footer_route(self):
        with tempfile.TemporaryDirectory(prefix="release-stale-cta-") as directory:
            root = Path(directory) / "repository"
            subprocess.run(
                [
                    "git",
                    "-c",
                    "maintenance.auto=false",
                    "clone",
                    "--quiet",
                    "--no-hardlinks",
                    os.fspath(ROOT),
                    os.fspath(root),
                ],
                check=True,
            )
            readme = root / "README.md"
            before, current, after = readme.read_text(encoding="utf-8").rpartition(
                AOA_URL
            )
            self.assertEqual(AOA_URL, current)
            readme.write_text(before + STALE_AOA_URL + after, encoding="utf-8")

            errors = release_acceptance_errors(root)

            self.assertIn("cta: stale AI Operators Academy route prohibited", errors)
            self.assertNotIn("cta: AI Operators Academy route required", errors)

    def test_release_acceptance_fails_closed_when_stale_route_scan_fails(self):
        real_git = _git

        def fail_stale_scan(root, *arguments):
            if arguments[:3] == ("grep", "-F", "-q"):
                return subprocess.CompletedProcess([], 2, b"", b"")
            return real_git(root, *arguments)

        with mock.patch(f"{__name__}._git", side_effect=fail_stale_scan):
            errors = release_acceptance_errors(ROOT)

        self.assertIn("cta: stale AI Operators Academy route prohibited", errors)

    def test_synthetic_external_denylist_covers_every_snapshot_without_disclosure(self):
        with tempfile.TemporaryDirectory(prefix="release-acceptance-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            terms = tuple(f"marker-{uuid.uuid4().hex}" for _ in range(3))
            denylist = base / "external-denylist.txt"
            denylist.write_text("\n".join(terms) + "\n", encoding="utf-8")

            (root / "history.bin").write_bytes(b"binary\0" + terms[0].encode())
            _fixture_git(root, "add", "history.bin")
            _fixture_git(root, "commit", "--quiet", "-m", "historical fixture")
            (root / "history.bin").unlink()
            _fixture_git(root, "add", "-u")
            _fixture_git(root, "commit", "--quiet", "-m", "remove fixture")

            (root / "index.txt").write_text(terms[1], encoding="utf-8")
            _fixture_git(root, "add", "index.txt")
            (root / "index.txt").write_text("neutral worktree\n", encoding="utf-8")
            (root / "worktree.txt").write_text(terms[2], encoding="utf-8")

            findings = scan_private_source_markers(root, denylist)

            self.assertEqual(
                ["history:marker", "index:marker", "worktree:marker"],
                findings,
            )
            self.assertTrue(all(term not in repr(findings) for term in terms))

    def test_external_denylist_symlink_is_rejected_without_reading_target(self):
        with tempfile.TemporaryDirectory(prefix="release-denylist-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            target = base / "target.txt"
            target.write_text(f"marker-{uuid.uuid4().hex}\n", encoding="utf-8")
            link = base / "denylist.txt"
            try:
                link.symlink_to(target)
            except OSError:
                self.skipTest("symbolic links are unavailable")

            with self.assertRaisesRegex(DenylistError, "regular file"):
                scan_private_source_markers(root, link)

    def test_external_denylist_change_during_read_fails_closed_without_disclosure(self):
        with tempfile.TemporaryDirectory(prefix="release-denylist-race-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            original = f"marker-{uuid.uuid4().hex}"
            replacement = f"marker-{uuid.uuid4().hex}"
            denylist = base / "external-denylist.txt"
            denylist.write_text(original + "\n", encoding="utf-8")
            real_read = os.read
            changed = False

            def rewrite_after_first_read(descriptor: int, size: int) -> bytes:
                nonlocal changed
                data = real_read(descriptor, size)
                if data and not changed:
                    denylist.write_text(replacement + "\n", encoding="utf-8")
                    changed = True
                return data

            with mock.patch.object(os, "read", side_effect=rewrite_after_first_read):
                with self.assertRaises(DenylistError) as caught:
                    scan_private_source_markers(root, denylist)

            message = str(caught.exception)
            self.assertTrue(changed)
            self.assertNotIn(original, message)
            self.assertNotIn(replacement, message)
            self.assertNotIn(str(denylist), message)
            self.assertIsNone(caught.exception.__cause__)

    def test_repository_local_denylist_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="release-denylist-local-") as directory:
            root = Path(directory) / "repository"
            _initialize_repository(root)
            denylist = root / "local-denylist.txt"
            denylist.write_text(f"marker-{uuid.uuid4().hex}\n", encoding="utf-8")

            with self.assertRaisesRegex(DenylistError, "outside the repository"):
                scan_private_source_markers(root, denylist)

    def test_non_head_reachable_blob_is_scanned(self):
        with tempfile.TemporaryDirectory(prefix="release-reachable-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            marker = f"marker-{uuid.uuid4().hex}"
            denylist = base / "external-denylist.txt"
            denylist.write_text(marker + "\n", encoding="utf-8")
            _fixture_git(root, "checkout", "--quiet", "-b", "side-ref")
            (root / "side.bin").write_bytes(b"binary\0" + marker.encode())
            _fixture_git(root, "add", "side.bin")
            _fixture_git(root, "commit", "--quiet", "-m", "side fixture")
            _fixture_git(root, "checkout", "--quiet", "main")

            self.assertEqual(
                ["history:marker"],
                scan_private_source_markers(root, denylist),
            )

    def test_non_head_reachable_path_is_scanned_without_disclosure(self):
        with tempfile.TemporaryDirectory(prefix="release-reachable-path-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            marker = f"marker-{uuid.uuid4().hex}"
            relative = f"retained-{marker}.txt"
            denylist = base / "external-denylist.txt"
            denylist.write_text(marker + "\n", encoding="utf-8")
            _fixture_git(root, "checkout", "--quiet", "-b", "side-path-ref")
            (root / relative).write_text("neutral body\n", encoding="utf-8")
            _fixture_git(root, "add", relative)
            _fixture_git(root, "commit", "--quiet", "-m", "side path fixture")
            _fixture_git(root, "checkout", "--quiet", "main")

            findings = scan_private_source_markers(root, denylist)

            self.assertEqual(["history:marker"], findings)
            self.assertNotIn(marker, repr(findings))
            self.assertNotIn(relative, repr(findings))

    def test_reachable_commit_metadata_is_scanned_without_disclosure(self):
        with tempfile.TemporaryDirectory(
            prefix="release-commit-metadata-"
        ) as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            markers = tuple(f"marker-{uuid.uuid4().hex}" for _ in range(4))
            denylist = base / "external-denylist.txt"
            denylist.write_text("\n".join(markers) + "\n", encoding="utf-8")
            tree = _fixture_git(root, "rev-parse", "HEAD^{tree}").strip()
            raw_commit = (
                b"tree " + tree + b"\n"
                + (
                    f"author {markers[0]} "
                    f"<{markers[1]}{chr(64)}example.invalid> 1 +0000\n"
                ).encode()
                + (
                    f"committer {markers[2]} "
                    f"<{markers[3]}{chr(64)}example.invalid> 1 +0000\n"
                ).encode()
                + b"\nsynthetic metadata fixture\n"
            )
            commit = _fixture_git(
                root,
                "hash-object",
                "-t",
                "commit",
                "-w",
                "--stdin",
                data=raw_commit,
            ).strip().decode("ascii")
            _fixture_git(root, "update-ref", "refs/heads/metadata-ref", commit)

            findings = scan_private_source_markers(root, denylist)

            self.assertEqual(["history-metadata:marker"], findings)
            self.assertTrue(all(marker not in repr(findings) for marker in markers))

    def test_invalid_utf8_reachable_path_fails_closed_without_disclosure(self):
        with tempfile.TemporaryDirectory(prefix="release-invalid-path-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            marker = f"marker-{uuid.uuid4().hex}"
            denylist = base / "external-denylist.txt"
            denylist.write_text(marker + "\n", encoding="utf-8")
            blob = _fixture_git(
                root, "hash-object", "-w", "--stdin", data=b"neutral body\n"
            ).strip()
            tree = _fixture_git(
                root,
                "mktree",
                "-z",
                data=b"100644 blob " + blob + b"\tinvalid-\xff.txt\0",
            ).strip().decode("ascii")
            commit = _fixture_git(
                root,
                "commit-tree",
                tree,
                data=b"invalid path fixture\n",
            ).strip().decode("ascii")
            _fixture_git(root, "update-ref", "refs/heads/invalid-path-ref", commit)

            findings = scan_private_source_markers(root, denylist)

            self.assertEqual(["history:unsafe-entry"], findings)
            self.assertNotIn(marker, repr(findings))
            self.assertNotIn("invalid", repr(findings))

    def test_repository_replace_state_fails_closed_before_marker_scan(self):
        with tempfile.TemporaryDirectory(prefix="release-integrity-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            marker = f"marker-{uuid.uuid4().hex}"
            denylist = base / "external-denylist.txt"
            denylist.write_text(marker + "\n", encoding="utf-8")
            head = _fixture_git(root, "rev-parse", "HEAD").strip().decode("ascii")
            _fixture_git(root, "replace", head, head)

            self.assertEqual(
                ["repository-integrity"],
                scan_private_source_markers(root, denylist),
            )

    def test_repository_graft_and_shallow_state_fail_closed(self):
        for state in ("grafts", "shallow"):
            with self.subTest(state=state), tempfile.TemporaryDirectory(
                prefix="release-integrity-"
            ) as directory:
                base = Path(directory)
                root = base / "repository"
                _initialize_repository(root)
                marker = f"marker-{uuid.uuid4().hex}"
                denylist = base / "external-denylist.txt"
                denylist.write_text(marker + "\n", encoding="utf-8")
                head = _fixture_git(root, "rev-parse", "HEAD").strip()
                git_dir = Path(
                    _fixture_git(root, "rev-parse", "--absolute-git-dir")
                    .strip()
                    .decode("utf-8")
                )
                target = git_dir / ("info/grafts" if state == "grafts" else "shallow")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(head + b"\n")

                self.assertEqual(
                    ["repository-integrity"],
                    scan_private_source_markers(root, denylist),
                )

    def test_ambient_git_object_directory_cannot_hide_reachable_metadata(self):
        with tempfile.TemporaryDirectory(prefix="release-ambient-git-") as directory:
            base = Path(directory)
            root = base / "repository"
            _initialize_repository(root)
            marker = f"marker-{uuid.uuid4().hex}"
            denylist = base / "external-denylist.txt"
            denylist.write_text(marker + "\n", encoding="utf-8")
            tree = _fixture_git(root, "rev-parse", "HEAD^{tree}").strip()
            raw_commit = (
                b"tree " + tree + b"\n"
                + f"author {marker} <release-test{chr(64)}example.invalid> 1 +0000\n".encode()
                + f"committer Fixture <release-test{chr(64)}example.invalid> 1 +0000\n".encode()
                + b"\nambient Git fixture\n"
            )
            commit = _fixture_git(
                root, "hash-object", "-t", "commit", "-w", "--stdin", data=raw_commit
            ).strip().decode("ascii")
            _fixture_git(root, "update-ref", "refs/heads/ambient-ref", commit)
            decoy = base / "empty-object-directory"
            decoy.mkdir()

            with mock.patch.dict(os.environ, {"GIT_OBJECT_DIRECTORY": str(decoy)}):
                findings = scan_private_source_markers(root, denylist)

            self.assertEqual(["history-metadata:marker"], findings)
            self.assertNotIn(marker, repr(findings))


if __name__ == "__main__":
    unittest.main()
