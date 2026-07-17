import json
import tempfile
import unittest
from pathlib import Path

from automation.brain.frontmatter import (
    ALLOWED_FIELDS,
    NOTE_TYPES,
    REQUIRED_FIELDS,
    SENSITIVITIES,
    STATUSES,
    governed_markdown,
    parse_note,
    validate_notes,
)
from automation.brain.graph import validate_graph


ROOT = Path(__file__).resolve().parents[2]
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


class FrontmatterTest(unittest.TestCase):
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

    def test_complete_note_passes(self):
        path = self.write("notes/alpha.md", note())

        parsed = parse_note(path)

        self.assertEqual(path, parsed.path)
        self.assertEqual("alpha", parsed.fields["id"])
        self.assertEqual(["alpha"], parsed.fields["tags"])
        self.assertEqual("# Alpha\n", parsed.body)
        self.assertEqual([], validate_notes(self.root))

    def test_duplicate_ids_fail_closed(self):
        self.write("notes/alpha.md", note())
        self.write("references/other.md", note())

        self.assertEqual(
            [
                "notes/alpha.md: duplicate-id: alpha",
                "references/other.md: duplicate-id: alpha",
            ],
            validate_notes(self.root),
        )

    def test_unknown_fields_fail_closed(self):
        content = note().replace("tags: [alpha]", "tags: [alpha]\nsurprise: no")
        self.write("alpha.md", content)

        self.assertEqual(
            ["alpha.md: unknown-field: surprise"],
            validate_notes(self.root),
        )

    def test_malformed_frontmatter_fails_closed(self):
        malformed = {
            "missing.md": "# no frontmatter\n",
            "unterminated.md": note().rsplit("---", 1)[0],
            "duplicate-key.md": note().replace("title: Alpha", "title: Alpha\ntitle: Again"),
            "nested.md": note().replace("tags: [alpha]", "tags: [[alpha]]"),
        }
        for path, content in malformed.items():
            self.write(path, content)

        errors = validate_notes(self.root)

        self.assertEqual(4, len(errors))
        for path in malformed:
            self.assertTrue(
                any(error.startswith(f"{path}: frontmatter:") for error in errors),
                errors,
            )

    def test_undecodable_note_fails_closed(self):
        path = self.root / "binary.md"
        path.write_bytes(b"---\nid: \xff\n---\n")

        self.assertEqual(
            ["binary.md: frontmatter: undecodable utf-8"],
            validate_notes(self.root),
        )

    def test_enum_date_tag_owner_and_summary_failures(self):
        replacements = {
            "status.md": ("status: draft", "status: pending", "invalid-status"),
            "sensitivity.md": (
                "sensitivity: internal", "sensitivity: secret", "invalid-sensitivity",
            ),
            "type.md": ("type: note", "type: memo", "invalid-type"),
            "date.md": ("created: 2026-07-16", "created: 2026-02-30", "invalid-date"),
            "order.md": ("updated: 2026-07-16", "updated: 2026-07-15", "date-order"),
            "tag.md": ("tags: [alpha]", "tags: [Alpha]", "invalid-tags"),
            "owner.md": (
                "owner: knowledge-owner", "owner: Knowledge Owner", "invalid-owner",
            ),
            "summary.md": (
                'summary: "Useful alpha note."', 'summary: ""', "invalid-summary",
            ),
        }
        for path, (old, new, _) in replacements.items():
            self.write(path, note(note_id=path[:-3]).replace(old, new))

        errors = validate_notes(self.root)

        for path, (_, _, category) in replacements.items():
            self.assertTrue(
                any(error.startswith(f"{path}: {category}:") for error in errors),
                errors,
            )

    def test_array_and_optional_field_contracts(self):
        invalid = {
            "empty-tags.md": note("empty-tags").replace("tags: [alpha]", "tags: []"),
            "scalar-tags.md": note("scalar-tags").replace("tags: [alpha]", "tags: alpha"),
            "bad-parent.md": note("bad-parent").replace(
                "tags: [alpha]", "tags: [alpha]\nparent: Parent"
            ),
            "bad-related.md": note("bad-related").replace(
                "tags: [alpha]", "tags: [alpha]\nrelated: [valid, Bad]"
            ),
            "bad-sha.md": note("bad-sha").replace(
                "tags: [alpha]", "tags: [alpha]\nsha256: ABC"
            ),
        }
        for path, content in invalid.items():
            self.write(path, content)

        errors = validate_notes(self.root)

        expected_categories = {
            "empty-tags.md": "invalid-tags",
            "scalar-tags.md": "invalid-tags",
            "bad-parent.md": "invalid-parent",
            "bad-related.md": "invalid-related",
            "bad-sha.md": "invalid-sha256",
        }
        for path, category in expected_categories.items():
            self.assertTrue(
                any(error.startswith(f"{path}: {category}:") for error in errors),
                errors,
            )

    def test_governed_markdown_has_only_explicit_exclusions(self):
        included = [
            self.write("README.md", note("root")),
            self.write("docs/guide.md", note("guide")),
            self.write("normal/nested.md", note("nested")),
        ]
        self.write("docs/superpowers/plan.md", "not a note")
        self.write(".worktrees/local/note.md", "not a note")
        self.write(".git/internal.md", "not a note")

        self.assertEqual(
            sorted(included, key=lambda path: path.relative_to(self.root).as_posix()),
            governed_markdown(self.root),
        )

    def test_exact_runtime_artifacts_are_not_governed(self):
        self.write("AGENTS.md", "runtime instructions")
        self.write("CHANGELOG.md", "release history")
        included = [
            self.write("notes/AGENTS.md", note("agents-note")),
            self.write("docs/guide.md", note("guide")),
        ]

        self.assertEqual(
            sorted(included, key=lambda path: path.relative_to(self.root).as_posix()),
            governed_markdown(self.root),
        )

    def test_malformed_single_quoted_scalar_fails_closed(self):
        self.write(
            "bad.md",
            note("bad").replace("title: Alpha", "title: 'Alpha'junk'"),
        )
        valid_path = self.write(
            "valid.md",
            note("valid").replace("title: Alpha", "title: 'Owner''s note'"),
        )

        self.assertEqual("Owner's note", parse_note(valid_path).fields["title"])
        self.assertEqual(
            ["bad.md: frontmatter: malformed single-quoted scalar at line 3"],
            validate_notes(self.root),
        )

    def test_invalid_values_are_not_leaked_in_diagnostics(self):
        content = note().replace("type: note", f"type: {SENSITIVE_SAMPLE}")
        content = content.replace("status: draft", f"status: {SENSITIVE_SAMPLE}")
        content = content.replace("sensitivity: internal", f"sensitivity: {SENSITIVE_SAMPLE}")
        content = content.replace("tags: [alpha]", f"tags: [alpha]\nsource: [{SENSITIVE_SAMPLE}]")
        self.write("alpha.md", content)

        errors = validate_notes(self.root)

        self.assertNotIn(SENSITIVE_SAMPLE, "\n".join(errors))
        self.assertEqual(
            [
                "alpha.md: invalid-sensitivity: unsupported value",
                "alpha.md: invalid-source: string required",
                "alpha.md: invalid-status: unsupported value",
                "alpha.md: invalid-type: unsupported value",
            ],
            errors,
        )

    def test_markdown_symlinks_are_discovered_and_rejected_without_reading(self):
        with tempfile.TemporaryDirectory() as external_directory:
            external = Path(external_directory) / "external.md"
            external.write_text(SENSITIVE_SAMPLE, encoding="utf-8")
            external_link = self.root / "external.md"
            dangling_link = self.root / "dangling.md"
            try:
                external_link.symlink_to(external)
                dangling_link.symlink_to(self.root / "absent.md")
            except (NotImplementedError, OSError) as error:
                self.skipTest(f"symlinks unavailable: {error}")

            expected = [
                "dangling.md: frontmatter: symbolic link not allowed",
                "external.md: frontmatter: symbolic link not allowed",
            ]
            paths = governed_markdown(self.root)
            note_errors = validate_notes(self.root)
            graph_errors = validate_graph(self.root)

            self.assertEqual([dangling_link, external_link], paths)
            self.assertEqual(expected, note_errors)
            self.assertEqual(expected, graph_errors)
            self.assertNotIn(SENSITIVE_SAMPLE, "\n".join(note_errors))

    def test_schema_and_runtime_contracts_remain_in_parity(self):
        schema = json.loads(
            (ROOT / "00-meta/frontmatter.schema.json").read_text(encoding="utf-8")
        )

        self.assertEqual(REQUIRED_FIELDS, frozenset(schema["required"]))
        self.assertEqual(ALLOWED_FIELDS, frozenset(schema["properties"]))
        self.assertEqual(STATUSES, frozenset(schema["properties"]["status"]["enum"]))
        self.assertEqual(
            SENSITIVITIES,
            frozenset(schema["properties"]["sensitivity"]["enum"]),
        )
        self.assertEqual(NOTE_TYPES, frozenset(schema["properties"]["type"]["enum"]))

    def test_quoted_array_items_parse_without_losing_content(self):
        content = note().replace(
            "tags: [alpha]",
            "tags: [alpha]\n"
            "related: [\"alpha, beta\", 'Owner''s note', \"quoted \\\"value\\\"\"]",
        )
        path = self.write("quoted.md", content)

        self.assertEqual(
            ["alpha, beta", "Owner's note", 'quoted "value"'],
            parse_note(path).fields["related"],
        )


if __name__ == "__main__":
    unittest.main()
