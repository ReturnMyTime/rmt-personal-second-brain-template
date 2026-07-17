import json
import sys
import tempfile
import unittest
from pathlib import Path

from automation.brain.github import (
    CommandResult,
    require_private_remote,
    run_command,
)


GIT_ROOT = ["git", "rev-parse", "--show-toplevel"]
GIT_REMOTES = ["git", "remote"]
GIT_ORIGIN = ["git", "remote", "get-url", "--all", "origin"]
GH_AUTH = ["gh", "auth", "status", "--hostname", "github.com", "--active"]
GH_VIEW = [
    "gh",
    "repo",
    "view",
    "ReturnMyTime/personal-brain",
    "--json",
    "visibility,nameWithOwner",
]
AT = chr(64)


class ScriptedRunner:
    def __init__(self, root: Path, responses: list[tuple[list[str], CommandResult]]):
        self.root = root
        self.responses = list(responses)
        self.calls: list[tuple[list[str], Path]] = []

    def __call__(self, arguments: list[str], cwd: Path) -> CommandResult:
        self.calls.append((arguments, cwd))
        if not self.responses:
            raise AssertionError(f"unexpected command: {arguments!r}")
        expected, response = self.responses.pop(0)
        if arguments != expected:
            raise AssertionError(f"expected {expected!r}, got {arguments!r}")
        if cwd != self.root:
            raise AssertionError(f"expected cwd {self.root!r}, got {cwd!r}")
        return response


def result(returncode: int = 0, stdout: str = "", stderr: str = "") -> CommandResult:
    return CommandResult(returncode, stdout, stderr)


class GitHubVisibilityTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def happy_prefix(self, origin: str = "https://github.com/ReturnMyTime/personal-brain.git"):
        return [
            (GIT_ROOT, result(stdout=f"{self.root}\n")),
            (GIT_REMOTES, result(stdout="origin\n")),
            (GIT_ORIGIN, result(stdout=f"{origin}\n")),
            (GH_AUTH, result()),
        ]

    def test_personalized_public_remote_fails_closed(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix()
            + [
                (
                    GH_VIEW,
                    result(
                        stdout=json.dumps(
                            {
                                "visibility": "PUBLIC",
                                "nameWithOwner": "ReturnMyTime/personal-brain",
                            }
                        )
                    ),
                )
            ],
        )

        self.assertEqual(
            ["github-visibility: repository is public"],
            require_private_remote(self.root, runner),
        )
        self.assertEqual([], runner.responses)

    def test_unknown_remote_visibility_fails_closed(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix()
            + [
                (
                    GH_VIEW,
                    result(
                        stdout=json.dumps(
                            {
                                "visibility": "mystery",
                                "nameWithOwner": "ReturnMyTime/personal-brain",
                            }
                        )
                    ),
                )
            ],
        )

        self.assertEqual(
            ["github-visibility: repository visibility is unknown"],
            require_private_remote(self.root, runner),
        )

    def test_authenticated_private_remote_passes(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix(f"git{AT}github.com:ReturnMyTime/personal-brain.git")
            + [
                (
                    GH_VIEW,
                    result(
                        stdout=json.dumps(
                            {
                                "visibility": "private",
                                "nameWithOwner": "returnmytime/PERSONAL-brain",
                            }
                        )
                    ),
                )
            ],
        )

        self.assertEqual([], require_private_remote(self.root, runner))
        self.assertEqual(
            [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
            [arguments for arguments, _ in runner.calls],
        )

    def test_invalid_roots_fail_before_commands(self):
        missing = self.root / "missing"
        regular = self.root / "file"
        regular.write_text("not a directory", encoding="utf-8")
        symlink = self.root / "link"
        symlink.symlink_to(self.root, target_is_directory=True)

        for candidate in (missing, regular, symlink):
            with self.subTest(candidate=candidate):
                runner = ScriptedRunner(candidate, [])
                self.assertEqual(
                    ["github-visibility: repository root is invalid"],
                    require_private_remote(candidate, runner),
                )
                self.assertEqual([], runner.calls)

    def test_missing_git_and_non_repository_are_distinct(self):
        cases = (
            (result(127), "github-visibility: git executable is unavailable"),
            (result(1), "github-visibility: not a Git repository"),
        )
        for response, expected in cases:
            with self.subTest(expected=expected):
                runner = ScriptedRunner(self.root, [(GIT_ROOT, response)])
                self.assertEqual([expected], require_private_remote(self.root, runner))
                self.assertEqual(1, len(runner.calls))

    def test_git_root_must_match_requested_directory(self):
        runner = ScriptedRunner(
            self.root,
            [(GIT_ROOT, result(stdout=f"{self.root.parent}\n"))],
        )

        self.assertEqual(
            ["github-visibility: Git repository root does not match"],
            require_private_remote(self.root, runner),
        )
        self.assertEqual(1, len(runner.calls))

    def test_only_one_origin_remote_is_allowed(self):
        cases = ("", "origin\nupstream\n", "upstream\n", "origin\norigin\n")
        for remotes in cases:
            with self.subTest(remotes=repr(remotes)):
                runner = ScriptedRunner(
                    self.root,
                    [
                        (GIT_ROOT, result(stdout=f"{self.root}\n")),
                        (GIT_REMOTES, result(stdout=remotes)),
                    ],
                )
                self.assertEqual(
                    ["github-visibility: origin remote is missing or ambiguous"],
                    require_private_remote(self.root, runner),
                )
                self.assertEqual(2, len(runner.calls))

    def test_malformed_and_credentialed_origins_stop_before_gh(self):
        origins = (
            "file:///tmp/private.git",
            "/tmp/private.git",
            f"https://token{AT}github.com/ReturnMyTime/personal-brain.git",
            f"https://user:token{AT}github.com/ReturnMyTime/personal-brain.git",
            "https://github.com/ReturnMyTime/personal-brain.git?token=secret",
            "https://example.com/ReturnMyTime/personal-brain.git",
            "https://github.com/ReturnMyTime/personal-brain.git\nsecond",
            f"ssh://other{AT}github.com/ReturnMyTime/personal-brain.git",
            "https://github.com:444/ReturnMyTime/personal-brain.git",
            f"ssh://git{AT}github.com:23/ReturnMyTime/personal-brain.git",
        )
        for origin in origins:
            with self.subTest(origin=origin.splitlines()[0]):
                runner = ScriptedRunner(
                    self.root,
                    self.happy_prefix(origin)[:3],
                )
                self.assertEqual(
                    ["github-visibility: origin remote is malformed"],
                    require_private_remote(self.root, runner),
                )
                self.assertEqual(3, len(runner.calls))

    def test_multiple_origin_urls_fail_before_gh(self):
        runner = ScriptedRunner(
            self.root,
            [
                (GIT_ROOT, result(stdout=f"{self.root}\n")),
                (GIT_REMOTES, result(stdout="origin\n")),
                (
                    GIT_ORIGIN,
                    result(
                        stdout=(
                            "https://github.com/ReturnMyTime/personal-brain.git\n"
                            "https://github.com/ReturnMyTime/other.git\n"
                        )
                    ),
                ),
            ],
        )

        self.assertEqual(
            ["github-visibility: origin remote is malformed"],
            require_private_remote(self.root, runner),
        )
        self.assertEqual(3, len(runner.calls))

    def test_remote_command_failures_are_not_mislabeled_as_remote_content(self):
        cases = (
            (
                [(GIT_ROOT, result(stdout=f"{self.root}\n")), (GIT_REMOTES, result(2))],
                "github-visibility: remote lookup failed",
            ),
            (
                [
                    (GIT_ROOT, result(stdout=f"{self.root}\n")),
                    (GIT_REMOTES, result(stdout="origin\n")),
                    (GIT_ORIGIN, result(2)),
                ],
                "github-visibility: origin lookup failed",
            ),
        )
        for responses, expected in cases:
            with self.subTest(expected=expected):
                runner = ScriptedRunner(self.root, responses)
                self.assertEqual([expected], require_private_remote(self.root, runner))

    def test_missing_gh_and_unauthenticated_are_distinct(self):
        cases = (
            (result(127), "github-visibility: gh executable is unavailable"),
            (result(1), "github-visibility: GitHub authentication is required"),
        )
        for response, expected in cases:
            with self.subTest(expected=expected):
                runner = ScriptedRunner(
                    self.root,
                    self.happy_prefix()[:3] + [(GH_AUTH, response)],
                )
                self.assertEqual([expected], require_private_remote(self.root, runner))
                self.assertEqual(4, len(runner.calls))

    def test_unrelated_ghes_auth_cannot_satisfy_github_dot_com(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix()[:3]
            + [
                (
                    GH_AUTH,
                    result(
                        1,
                        stderr="enterprise host active; github.com account inactive",
                    ),
                )
            ],
        )

        self.assertEqual(
            ["github-visibility: GitHub authentication is required"],
            require_private_remote(self.root, runner),
        )
        self.assertEqual(GH_AUTH, runner.calls[-1][0])

    def test_repository_view_command_failure_is_stable_and_redacted(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix()
            + [(GH_VIEW, result(1, "secret-output", "token=secret-error"))],
        )

        findings = require_private_remote(self.root, runner)

        self.assertEqual(["github-visibility: repository lookup failed"], findings)
        self.assertNotIn("secret", " ".join(findings))

    def test_gh_disappearing_before_lookup_is_reported_as_missing(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix() + [(GH_VIEW, result(127))],
        )

        self.assertEqual(
            ["github-visibility: gh executable is unavailable"],
            require_private_remote(self.root, runner),
        )

    def test_malformed_json_and_schema_fail_closed(self):
        payloads = (
            "not json",
            "[]",
            "{}",
            json.dumps({"visibility": "PRIVATE"}),
            json.dumps(
                {
                    "visibility": "PRIVATE",
                    "nameWithOwner": "ReturnMyTime/personal-brain",
                    "extra": "field",
                }
            ),
            json.dumps(
                {
                    "visibility": 1,
                    "nameWithOwner": "ReturnMyTime/personal-brain",
                }
            ),
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                runner = ScriptedRunner(
                    self.root,
                    self.happy_prefix() + [(GH_VIEW, result(stdout=payload))],
                )
                self.assertEqual(
                    ["github-visibility: GitHub response is malformed"],
                    require_private_remote(self.root, runner),
                )

    def test_duplicate_json_fields_fail_closed(self):
        payload = (
            '{"visibility":"PUBLIC","visibility":"PRIVATE",'
            '"nameWithOwner":"ReturnMyTime/personal-brain"}'
        )
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix() + [(GH_VIEW, result(stdout=payload))],
        )

        self.assertEqual(
            ["github-visibility: GitHub response is malformed"],
            require_private_remote(self.root, runner),
        )

    def test_name_with_owner_must_correspond_to_origin(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix()
            + [
                (
                    GH_VIEW,
                    result(
                        stdout=json.dumps(
                            {
                                "visibility": "PRIVATE",
                                "nameWithOwner": "ReturnMyTime/different",
                            }
                        )
                    ),
                )
            ],
        )

        self.assertEqual(
            ["github-visibility: GitHub repository identity does not match origin"],
            require_private_remote(self.root, runner),
        )

    def test_internal_visibility_has_its_own_category(self):
        runner = ScriptedRunner(
            self.root,
            self.happy_prefix()
            + [
                (
                    GH_VIEW,
                    result(
                        stdout=json.dumps(
                            {
                                "visibility": "INTERNAL",
                                "nameWithOwner": "ReturnMyTime/personal-brain",
                            }
                        )
                    ),
                )
            ],
        )

        self.assertEqual(
            ["github-visibility: repository is internal"],
            require_private_remote(self.root, runner),
        )

    def test_run_command_reports_missing_executable_without_secret_echo(self):
        missing = "definitely-not-an-installed-command-token-secret"

        command_result = run_command([missing, "another-secret"], self.root)

        self.assertEqual(127, command_result.returncode)
        self.assertEqual("", command_result.stdout)
        self.assertEqual("", command_result.stderr)
        self.assertNotIn("secret", repr(command_result))

    def test_run_command_blanks_both_streams_on_nonzero_exit(self):
        command_result = run_command(
            [
                sys.executable,
                "-c",
                "import sys; print('stdout-secret'); "
                "print('stderr-secret', file=sys.stderr); raise SystemExit(9)",
            ],
            self.root,
        )

        self.assertEqual(9, command_result.returncode)
        self.assertEqual("", command_result.stdout)
        self.assertEqual("", command_result.stderr)
        self.assertNotIn("secret", repr(command_result))

    def test_run_command_reports_permission_or_bad_executable_as_unavailable(self):
        bad_executable = self.root / "bad-executable"
        bad_executable.write_text("not an executable format", encoding="utf-8")
        bad_executable.chmod(0o644)

        command_result = run_command([str(bad_executable)], self.root)

        self.assertEqual(126, command_result.returncode)
        self.assertEqual("", command_result.stdout)
        self.assertEqual("", command_result.stderr)


if __name__ == "__main__":
    unittest.main()
