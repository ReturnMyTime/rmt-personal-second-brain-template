import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from automation.brain.github import require_private_remote, run_command
from automation.tests.test_github_visibility import (
    AT,
    GH_AUTH,
    GH_VIEW,
    GIT_ORIGIN,
    GIT_REMOTES,
    GIT_ROOT,
    ScriptedRunner,
    result,
)


class PivotingRunner:
    def __init__(
        self,
        canonical: Path,
        alias: Path,
        alternate: Path,
        pivot_after: int,
        responses,
    ):
        self.canonical = canonical
        self.alias = alias
        self.alternate = alternate
        self.pivot_after = pivot_after
        self.responses = list(responses)
        self.calls = []

    def __call__(self, arguments, cwd):
        if cwd != self.canonical:
            raise AssertionError(f"unsafe cwd: {cwd!r}")
        self.calls.append(arguments)
        response = self.responses.pop(0)
        if len(self.calls) == self.pivot_after:
            self.alias.unlink()
            self.alias.symlink_to(self.alternate, target_is_directory=True)
        return response


class GitHubVisibilityHardeningTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()

    def canonical_fixture(self):
        first = self.base / "first"
        second = self.base / "second"
        first.mkdir()
        second.mkdir()
        canonical = first / "repo"
        alternate = second / "repo"
        canonical.mkdir()
        alternate.mkdir()
        alias = self.base / "alias"
        alias.symlink_to(first, target_is_directory=True)
        return alias / "repo", canonical, alternate, alias

    def private_responses(self, canonical: Path, origin=None):
        remote = origin or "https://github.com/ReturnMyTime/personal-brain.git"
        return [
            result(stdout=f"{canonical}\n"),
            result(stdout="origin\n"),
            result(stdout=f"{remote}\n"),
            result(),
            result(
                stdout=json.dumps(
                    {
                        "visibility": "PRIVATE",
                        "nameWithOwner": "ReturnMyTime/personal-brain",
                    }
                )
            ),
        ]

    def test_symlinked_parent_uses_only_canonical_cwd(self):
        requested, canonical, _, _ = self.canonical_fixture()
        runner = ScriptedRunner(
            canonical,
            list(
                zip(
                    [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
                    self.private_responses(canonical),
                )
            ),
        )

        self.assertEqual([], require_private_remote(requested, runner))
        self.assertTrue(all(cwd == canonical for _, cwd in runner.calls))

    def test_parent_symlink_pivot_fails_after_first_or_second_call(self):
        for pivot_after in (1, 2):
            with self.subTest(pivot_after=pivot_after):
                with tempfile.TemporaryDirectory(dir=self.base) as directory:
                    branch = Path(directory)
                    first = branch / "first"
                    second = branch / "second"
                    first.mkdir()
                    second.mkdir()
                    canonical = first / "repo"
                    alternate = second / "repo"
                    canonical.mkdir()
                    alternate.mkdir()
                    alias = branch / "alias"
                    alias.symlink_to(first, target_is_directory=True)
                    requested = alias / "repo"
                    runner = PivotingRunner(
                        canonical,
                        alias,
                        second,
                        pivot_after,
                        self.private_responses(canonical),
                    )

                    self.assertEqual(
                        ["github-visibility: repository root is invalid"],
                        require_private_remote(requested, runner),
                    )
                    self.assertEqual(pivot_after, len(runner.calls))
                    self.assertNotIn(GIT_ORIGIN, runner.calls[:2])

    def test_parent_pivot_during_response_parse_fails_final_revalidation(self):
        requested, canonical, alternate, alias = self.canonical_fixture()
        runner = ScriptedRunner(
            canonical,
            list(
                zip(
                    [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
                    self.private_responses(canonical),
                )
            ),
        )
        original_loads = json.loads

        def pivoting_loads(*arguments, **keywords):
            alias.unlink()
            alias.symlink_to(alternate.parent, target_is_directory=True)
            return original_loads(*arguments, **keywords)

        with patch("automation.brain.github.json.loads", side_effect=pivoting_loads):
            self.assertEqual(
                ["github-visibility: repository root is invalid"],
                require_private_remote(requested, runner),
            )

    def test_oversize_and_deep_json_are_rejected_before_decoding(self):
        root = self.base
        payloads = (
            "[" * 250_000 + "]" * 250_000,
            "[" * 32 + "0" + "]" * 32,
        )
        for payload in payloads:
            with self.subTest(size=len(payload)):
                runner = ScriptedRunner(
                    root,
                    list(
                        zip(
                            [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
                            self.private_responses(root)[:-1]
                            + [result(stdout=payload)],
                        )
                    ),
                )
                with patch(
                    "automation.brain.github.json.loads",
                    side_effect=AssertionError("decoder must not run"),
                ):
                    self.assertEqual(
                        ["github-visibility: GitHub response is malformed"],
                        require_private_remote(root, runner),
                    )

    def test_brackets_and_escapes_inside_json_string_do_not_count_as_nesting(self):
        root = self.base
        payload = json.dumps(
            {
                "visibility": 'mystery "[[[{{{\\ still a string',
                "nameWithOwner": "ReturnMyTime/personal-brain",
            }
        )
        runner = ScriptedRunner(
            root,
            list(
                zip(
                    [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
                    self.private_responses(root)[:-1] + [result(stdout=payload)],
                )
            ),
        )

        self.assertEqual(
            ["github-visibility: repository visibility is unknown"],
            require_private_remote(root, runner),
        )

    def test_decoder_resource_errors_are_stable_and_redacted(self):
        for failure in (RecursionError(), MemoryError()):
            with self.subTest(failure=type(failure).__name__):
                runner = ScriptedRunner(
                    self.base,
                    list(
                        zip(
                            [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
                            self.private_responses(self.base),
                        )
                    ),
                )
                with patch("automation.brain.github.json.loads", side_effect=failure):
                    self.assertEqual(
                        ["github-visibility: GitHub response is malformed"],
                        require_private_remote(self.base, runner),
                    )

    def test_large_integer_decoder_value_error_is_stable_and_redacted(self):
        payload = (
            '{"visibility":'
            + ("9" * 5_000)
            + ',"nameWithOwner":"ReturnMyTime/personal-brain"}'
        )
        runner = ScriptedRunner(
            self.base,
            list(
                zip(
                    [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
                    self.private_responses(self.base)[:-1] + [result(stdout=payload)],
                )
            ),
        )

        self.assertEqual(
            ["github-visibility: GitHub response is malformed"],
            require_private_remote(self.base, runner),
        )

    def test_undecodable_subprocess_streams_are_blank_and_stable(self):
        for returncode in (0, 7):
            with self.subTest(returncode=returncode):
                program = (
                    "import sys; payload=bytes([255]); "
                    "sys.stdout.buffer.write(payload); "
                    "sys.stderr.buffer.write(payload); "
                    f"raise SystemExit({returncode})"
                )

                command_result = run_command(
                    [sys.executable, "-c", program],
                    self.base,
                )

                self.assertEqual(125, command_result.returncode)
                self.assertEqual("", command_result.stdout)
                self.assertEqual("", command_result.stderr)
                self.assertNotIn("255", repr(command_result))

    def test_casefold_scp_and_default_ports_are_valid(self):
        origins = (
            f"git{AT}GitHub.COM:ReturnMyTime/personal-brain.git",
            "https://github.com:443/ReturnMyTime/personal-brain.git",
            f"ssh://git{AT}github.com:22/ReturnMyTime/personal-brain.git",
        )
        for origin in origins:
            with self.subTest(origin=origin):
                runner = ScriptedRunner(
                    self.base,
                    list(
                        zip(
                            [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
                            self.private_responses(self.base, origin),
                        )
                    ),
                )
                self.assertEqual([], require_private_remote(self.base, runner))

    def test_exit_126_is_executable_unavailable_for_git_and_gh(self):
        cases = (
            (
                [result(126)],
                "github-visibility: git executable is unavailable",
            ),
            (
                self.private_responses(self.base)[:1] + [result(126)],
                "github-visibility: git executable is unavailable",
            ),
            (
                self.private_responses(self.base)[:2] + [result(126)],
                "github-visibility: git executable is unavailable",
            ),
            (
                self.private_responses(self.base)[:3] + [result(126)],
                "github-visibility: gh executable is unavailable",
            ),
            (
                self.private_responses(self.base)[:4] + [result(126)],
                "github-visibility: gh executable is unavailable",
            ),
        )
        commands = (
            [GIT_ROOT],
            [GIT_ROOT, GIT_REMOTES],
            [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN],
            [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH],
            [GIT_ROOT, GIT_REMOTES, GIT_ORIGIN, GH_AUTH, GH_VIEW],
        )
        for index, (responses, expected) in enumerate(cases):
            with self.subTest(expected=expected, calls=len(responses)):
                runner = ScriptedRunner(
                    self.base,
                    list(zip(commands[index], responses)),
                )
                self.assertEqual([expected], require_private_remote(self.base, runner))


if __name__ == "__main__":
    unittest.main()
