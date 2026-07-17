import sys
import tempfile
import time
import unittest
from pathlib import Path

from automation.brain.graph import validate_graph


SENSITIVE_SAMPLE = "sk_" + "SEC" + "RET-do-not-leak"


def note(note_id="alpha", parent=None, related=None, body="# Alpha\n"):
    fields = [
        "---", f"id: {note_id}", "title: Alpha", "type: note",
        "status: draft", "sensitivity: internal", 'summary: "Useful alpha note."',
        "owner: knowledge-owner", "created: 2026-07-16", "updated: 2026-07-16",
        "tags: [alpha]",
    ]
    if related:
        fields.append(f"related: [{', '.join(related)}]")
    if parent:
        fields.append(f"parent: {parent}")
    return "\n".join([*fields, "---", "", body])


class GraphTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def write(self, relative_path, content):
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def write_root_moc(self, relative_path="README.md", note_id="root"):
        return self.write(
            relative_path,
            note(note_id).replace("type: note", "type: moc"),
        )

    def test_dangling_parent_and_related_fail_closed(self):
        self.write_root_moc()
        self.write(
            "notes/alpha.md",
            note(parent="missing-parent", related=["root", "missing-related"]),
        )

        self.assertEqual(
            [
                "notes/alpha.md: parent: missing-parent",
                "notes/alpha.md: related: missing-related",
            ],
            validate_graph(self.root),
        )

    def test_wikilink_must_resolve(self):
        self.write_root_moc()
        self.write(
            "notes/alpha.md",
            note(parent="root", body="Known [[root|Root]] and unknown [[missing]].\n"),
        )

        self.assertEqual(
            ["notes/alpha.md: wikilink: missing"],
            validate_graph(self.root),
        )

    def test_root_and_domain_mocs_may_omit_parent(self):
        self.write_root_moc()
        self.write_root_moc("work/README.md", "work")

        self.assertEqual([], validate_graph(self.root))

    def test_nested_readme_moc_requires_parent(self):
        self.write_root_moc()
        self.write_root_moc("notes/deep/README.md", "deep")

        self.assertEqual(
            ["notes/deep/README.md: parent: missing"],
            validate_graph(self.root),
        )

    def test_every_other_note_requires_one_scalar_parent(self):
        self.write_root_moc()
        self.write("notes/missing.md", note("missing"))
        self.write(
            "notes/array.md",
            note("array").replace("tags: [alpha]", "tags: [alpha]\nparent: [root]"),
        )

        self.assertEqual(
            [
                "notes/array.md: parent: must be one scalar id",
                "notes/missing.md: parent: missing",
            ],
            validate_graph(self.root),
        )

    def test_wikilinks_in_code_and_comments_are_ignored(self):
        self.write_root_moc()
        body = """Visible [[root]].

`[[inline-missing]]`

```text
[[fenced-missing]]
```

~~~text
[[tilde-missing]]
~~~

<!-- [[comment-missing]] -->
"""
        self.write("notes/alpha.md", note(parent="root", body=body))

        self.assertEqual([], validate_graph(self.root))

    def test_comment_tokens_in_inline_code_do_not_hide_active_wikilinks(self):
        self.write_root_moc()
        self.write(
            "notes/alpha.md",
            note(parent="root", body="`<!--` [[missing]] `-->`\n"),
        )

        self.assertEqual(
            ["notes/alpha.md: wikilink: missing"],
            validate_graph(self.root),
        )

    def test_unclosed_inline_tick_does_not_hide_active_wikilink(self):
        self.write_root_moc()
        self.write(
            "notes/alpha.md",
            note(parent="root", body="`unclosed [[missing]]\n"),
        )

        self.assertEqual(
            ["notes/alpha.md: wikilink: missing"],
            validate_graph(self.root),
        )

    def test_many_unclosed_inline_runs_are_bounded(self):
        self.write_root_moc()
        runs = " ".join("`" * length for length in range(1, 1001))
        self.write(
            "notes/adversarial.md",
            note("adversarial", parent="root", body=f"{runs} [[missing]]\n"),
        )

        previous_limit = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(64)
            started = time.monotonic()
            errors = validate_graph(self.root)
            elapsed = time.monotonic() - started
        finally:
            sys.setrecursionlimit(previous_limit)

        self.assertEqual(
            ["notes/adversarial.md: wikilink: missing"],
            errors,
        )
        self.assertLess(elapsed, 2.0)

    def test_fenced_tick_cannot_close_outside_inline_candidate(self):
        self.write_root_moc()
        body = "` [[missing]]\n" + "```text\n" + "`\n" + "```\n"
        self.write(
            "notes/alpha.md",
            note(parent="root", body=body),
        )

        self.assertEqual(
            ["notes/alpha.md: wikilink: missing"],
            validate_graph(self.root),
        )

    def test_comment_open_in_fence_does_not_hide_link_after_fence(self):
        self.write_root_moc()
        body = """```text
<!--
```
[[missing]]
-->
"""
        self.write("notes/alpha.md", note(parent="root", body=body))

        self.assertEqual(
            ["notes/alpha.md: wikilink: missing"],
            validate_graph(self.root),
        )

    def test_invalid_graph_targets_are_not_leaked(self):
        self.write_root_moc()
        self.write(
            "notes/alpha.md",
            note().replace(
                "tags: [alpha]",
                f"tags: [alpha]\nparent: {SENSITIVE_SAMPLE}\nrelated: [{SENSITIVE_SAMPLE}]",
            ),
        )

        errors = validate_graph(self.root)

        self.assertNotIn(SENSITIVE_SAMPLE, "\n".join(errors))
        self.assertEqual(
            [
                "notes/alpha.md: parent: invalid id",
                "notes/alpha.md: related: invalid id",
            ],
            errors,
        )

    def test_duplicate_ids_make_graph_ambiguous(self):
        self.write_root_moc()
        self.write("notes/one.md", note("same", parent="root"))
        self.write("notes/two.md", note("same", parent="root"))

        self.assertEqual(
            [
                "notes/one.md: duplicate-id: same",
                "notes/two.md: duplicate-id: same",
            ],
            validate_graph(self.root),
        )


if __name__ == "__main__":
    unittest.main()
