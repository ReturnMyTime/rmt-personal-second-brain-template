import subprocess
import tempfile
import unittest
from pathlib import Path

from automation.brain.scope import parse_scope_policy, validate_staged_scope


POLICY_HEADER = "identity|allowed-prefixes"


def policy(*rows):
    body = "\n".join((POLICY_HEADER, *rows))
    return (
        "# Agent scopes\n\n"
        "<!-- agent-scopes:v1:start -->\n"
        "```agent-scopes-v1\n"
        f"{body}\n"
        "```\n"
        "<!-- agent-scopes:v1:end -->\n"
    )


class ScopePolicyTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.git("init", "-q")
        self.git("config", "user.name", "test-runner")
        self.git("config", "user.email", "test-runner")

    def tearDown(self):
        self.temporary_directory.cleanup()

    def git(self, *arguments, check=True):
        return subprocess.run(
            ["git", *arguments],
            cwd=self.root,
            check=check,
            text=True,
            capture_output=True,
        )

    def write(self, relative_path, content="content\n"):
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def commit_policy(self, text):
        self.write("00-meta/agent-scopes.md", text)
        self.git("add", "00-meta/agent-scopes.md")
        self.git("commit", "-q", "-m", "test: add scope policy")

    def stage(self, relative_path, content="staged\n"):
        self.write(relative_path, content)
        self.git("add", relative_path)

    def test_agent_scope_policy_fails_closed(self):
        self.commit_policy(policy())
        self.stage("inbox/new.md")

        errors = validate_staged_scope(self.root, "agent:unlisted")

        self.assertEqual(["scope: agent identity is not listed in committed policy"], errors)

    def test_listed_agent_is_limited_to_exact_slash_prefixes(self):
        self.commit_policy(policy("agent:researcher|10-learning-knowledge/,inbox/"))
        self.stage("10-learning-knowledge/allowed.md")
        self.stage("inbox/allowed.md")
        self.stage("inbox-similar/denied.md")

        errors = validate_staged_scope(self.root, "agent:researcher")

        self.assertEqual(["scope: staged path is outside allowed prefixes"], errors)

    def test_malformed_or_duplicate_policy_fails_whole_policy(self):
        email_prefix = "".join(("person", chr(64), "example", ".", "com/"))
        malformed_policies = (
            policy("agent:one|inbox/", "agent:ONE|projects/"),
            policy("person:one|inbox/"),
            policy("agent:one|../private/"),
            policy("agent:one|/absolute/"),
            policy("agent:one|inbox"),
            policy("agent:one|inbox\\nested/"),
            policy("agent:one| inbox/"),
            policy("agent:one|"),
            policy("agent:one|*/"),
            policy("agent:one|inbox?/"),
            policy(f"agent:one|{email_prefix}"),
            policy("not-a-row"),
            policy() + policy(),
            "# Missing block\n",
        )
        for index, malformed in enumerate(malformed_policies):
            with self.subTest(index=index):
                with self.assertRaisesRegex(ValueError, "invalid scope policy"):
                    parse_scope_policy(malformed)

    def test_mixed_case_identity_cannot_bypass(self):
        self.commit_policy(policy("agent:researcher|inbox/"))
        self.stage("projects/denied.md")

        errors = validate_staged_scope(self.root, "Agent:Researcher")

        self.assertEqual(["scope: malformed agent identity"], errors)

    def test_human_identity_is_unrestricted(self):
        self.commit_policy(policy())
        self.stage("anywhere/change.md")

        self.assertEqual([], validate_staged_scope(self.root, "human:operator"))

    def test_staged_symlink_fails_closed(self):
        self.commit_policy(policy("agent:researcher|inbox/"))
        link = self.root / "inbox/link.md"
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to("../outside.md")
        except (NotImplementedError, OSError) as error:
            self.skipTest(f"symlinks unavailable: {error}")
        self.git("add", "inbox/link.md")

        errors = validate_staged_scope(self.root, "agent:researcher")

        self.assertEqual(["scope: staged symbolic links are not allowed"], errors)

    def test_deleted_symlink_source_fails_closed(self):
        self.commit_policy(policy("agent:researcher|inbox/"))
        link = self.root / "inbox/link.md"
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to("../outside.md")
        except (NotImplementedError, OSError) as error:
            self.skipTest(f"symlinks unavailable: {error}")
        self.git("add", "inbox/link.md")
        self.git("commit", "-q", "-m", "test: add symlink")
        link.unlink()
        self.git("add", "-u")

        errors = validate_staged_scope(self.root, "agent:researcher")

        self.assertEqual(["scope: staged symbolic links are not allowed"], errors)

    def test_rename_source_and_destination_are_both_checked(self):
        self.commit_policy(policy("agent:researcher|inbox/"))
        self.write("inbox/original.md")
        self.git("add", "inbox/original.md")
        self.git("commit", "-q", "-m", "test: add original")
        (self.root / "inbox/original.md").rename(self.root / "outside.md")
        self.git("add", "-A")

        errors = validate_staged_scope(self.root, "agent:researcher")

        self.assertEqual(["scope: staged path is outside allowed prefixes"], errors)

    def test_copy_source_and_destination_are_both_checked(self):
        self.commit_policy(policy("agent:researcher|inbox/"))
        self.write("outside/original.md", "copy source\n")
        self.git("add", "outside/original.md")
        self.git("commit", "-q", "-m", "test: add copy source")
        self.stage("inbox/copied.md", "copy source\n")

        errors = validate_staged_scope(self.root, "agent:researcher")

        self.assertEqual(["scope: staged path is outside allowed prefixes"], errors)

    def test_committed_policy_resists_staged_weakening(self):
        self.commit_policy(policy("agent:researcher|inbox/"))
        self.stage(
            "00-meta/agent-scopes.md",
            policy("agent:researcher|inbox/,projects/,00-meta/"),
        )
        self.stage("projects/denied.md")

        errors = validate_staged_scope(self.root, "agent:researcher")

        self.assertEqual(
            [
                "scope: staged path is outside allowed prefixes",
                "scope: staged path is outside allowed prefixes",
            ],
            errors,
        )

    def test_parser_returns_exact_normalized_mapping(self):
        self.assertEqual(
            {"agent:researcher": ("10-learning-knowledge/", "inbox/")},
            parse_scope_policy(
                policy("agent:researcher|10-learning-knowledge/,inbox/")
            ),
        )

    def test_missing_repository_fails_closed(self):
        missing = self.root / "missing"

        self.assertEqual(
            ["scope: committed policy is unavailable"],
            validate_staged_scope(missing, "agent:researcher"),
        )


if __name__ == "__main__":
    unittest.main()
