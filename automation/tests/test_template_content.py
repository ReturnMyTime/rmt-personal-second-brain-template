import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from automation.brain.frontmatter import governed_markdown, parse_note, validate_notes
from automation.brain.graph import validate_graph
from automation.brain.template import (
    DOMAIN_IDS,
    IDENTITY_TOKENS,
    RENDERED_CONTENT_TARGETS,
    RUNBOOK_IDS,
    TEMPLATE_FILES,
    TEMPLATE_IDS,
    validate_personalized_content,
    validate_template_content,
)


ROOT = Path(__file__).resolve().parents[2]


def template_content_text(root):
    root = Path(root)
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in governed_markdown(root)
        if path != root / "README.md"
    )


def governed_note(
    note_id, parent, note_type="note", body="# Evidence\n", status="active"
):
    return "\n".join(
        [
            "---",
            f"id: {note_id}",
            "title: Evidence-backed record",
            f"type: {note_type}",
            f"status: {status}",
            "sensitivity: public",
            'summary: "Evidence-backed record added after personalization."',
            "owner: knowledge-owner",
            "created: 2026-07-16",
            "updated: 2026-07-16",
            "tags: [evidence]",
            f"parent: {parent}",
            "---",
            "",
            body,
        ]
    )


class TemplateContentTest(unittest.TestCase):
    def render_content_targets(self, root):
        for relative in RENDERED_CONTENT_TARGETS:
            path = root / relative
            if not path.is_file() or path.is_symlink():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for token in IDENTITY_TOKENS:
                text = text.replace(token, "personalized-value")
            text = text.replace(
                "Template state: no active personal content is stored here.",
                "Personalized repository content follows its evidence policy.",
            )
            path.write_text(text, encoding="utf-8")

    def test_fresh_process_validates_only_rendered_content_targets(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            self.render_content_targets(root)
            script = "\n".join(
                [
                    "import json, sys",
                    "from pathlib import Path",
                    "from automation.brain.template import (",
                    "    IDENTITY_TOKENS, TEMPLATE_CONTENT_FREE_ASSERTION,",
                    "    validate_personalized_content, validate_template_content,",
                    ")",
                    "root = Path(sys.argv[1])",
                    "print(json.dumps({",
                    "    'tokens': IDENTITY_TOKENS,",
                    "    'assertion': TEMPLATE_CONTENT_FREE_ASSERTION,",
                    "    'personalized': validate_personalized_content(root),",
                    "    'template': validate_template_content(root),",
                    "}))",
                ]
            )

            result = subprocess.run(
                [sys.executable, "-c", script, str(root)],
                cwd=ROOT,
                check=True,
                text=True,
                capture_output=True,
            )
            payload = json.loads(result.stdout)

            self.assertEqual(["__PERSON_NAME__", "__BRAIN_SLUG__"], payload["tokens"])
            self.assertEqual(
                "Template state: no active personal content is stored here.",
                payload["assertion"],
            )
            self.assertEqual([], payload["personalized"])
            self.assertTrue(payload["template"])

    def test_every_domain_has_one_valid_moc(self):
        self.assertEqual(
            {
                "00-meta": "meta-moc",
                "01-self": "self-moc",
                "02-family-household": "family-household-moc",
                "03-health-wellness": "health-wellness-moc",
                "04-wealth-family-office": "wealth-family-office-moc",
                "05-home-assets": "home-assets-moc",
                "06-relationships-community": "relationships-community-moc",
                "07-business-portfolio": "business-portfolio-moc",
                "08-career-personal-brand": "career-personal-brand-moc",
                "09-lifestyle-experiences": "lifestyle-experiences-moc",
                "10-learning-knowledge": "learning-knowledge-moc",
                "11-administration-readiness": "administration-readiness-moc",
                "12-integrations": "integrations-moc",
            },
            DOMAIN_IDS,
        )
        for directory, note_id in DOMAIN_IDS.items():
            markdown = sorted((ROOT / directory).rglob("*.md"))
            expected = [ROOT / directory / "README.md"]
            if directory == "00-meta":
                self.assertIn(expected[0], markdown)
            else:
                self.assertEqual(expected, markdown)
            note = parse_note(expected[0])
            self.assertEqual(note_id, note.fields["id"])
            self.assertEqual("moc", note.fields["type"])

        expected_owners = {
            "00-meta": "knowledge-owner",
            "01-self": "knowledge-owner",
            "02-family-household": "household-operator",
            "03-health-wellness": "wellness-owner",
            "04-wealth-family-office": "family-office-owner",
            "05-home-assets": "household-operator",
            "06-relationships-community": "relationship-owner",
            "07-business-portfolio": "portfolio-owner",
            "08-career-personal-brand": "portfolio-owner",
            "09-lifestyle-experiences": "household-operator",
            "10-learning-knowledge": "knowledge-owner",
            "11-administration-readiness": "household-operator",
            "12-integrations": "automation-owner",
        }
        for directory, owner in expected_owners.items():
            self.assertEqual(owner, parse_note(ROOT / directory / "README.md").fields["owner"])

        self.assertEqual([], validate_notes(ROOT))
        self.assertEqual([], validate_graph(ROOT))

    def test_template_contains_no_active_personal_content(self):
        self.assertEqual([], validate_template_content(ROOT))
        self.assertEqual(
            {
                "managed-agents/runbooks/destroy.md": "managed-agent-destroy",
                "managed-agents/runbooks/maintain.md": "managed-agent-maintain",
                "managed-agents/runbooks/provision.md": "managed-agent-provision",
            },
            RUNBOOK_IDS,
        )
        for relative, note_id in RUNBOOK_IDS.items():
            note = parse_note(ROOT / relative)
            self.assertEqual(note_id, note.fields["id"])
            self.assertEqual("managed-agents-moc", note.fields["parent"])
        content_text = template_content_text(ROOT)
        self.assertNotIn("__PERSON_NAME__", content_text)
        root_readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(1, root_readme.count("__PERSON_NAME__"))
        self.assertIn("is an installation placeholder", root_readme)
        self.assertIn("__BRAIN_SLUG__", (ROOT / "00-meta/frontmatter.schema.json").read_text())

    def test_ignored_superpowers_docs_do_not_affect_template_content_scan(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "00-meta").mkdir()
            (root / "00-meta/conventions.md").write_text(
                "Public template guidance.\n", encoding="utf-8"
            )
            (root / "docs/superpowers").mkdir(parents=True)
            (root / "docs/superpowers/plan.md").write_text(
                "__PERSON_NAME__\n", encoding="utf-8"
            )

            content_text = template_content_text(root)

            self.assertNotIn("__PERSON_NAME__", content_text)

    def test_template_rejects_unexpected_utility_markdown(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            (root / "projects/active-personal-fact.md").write_text(
                governed_note("active-personal-fact", "projects-moc"),
                encoding="utf-8",
            )

            self.assertEqual([], validate_notes(root))
            self.assertEqual([], validate_graph(root))
            errors = validate_template_content(root)

            self.assertTrue(any("template-scaffold" in error for error in errors), errors)

    def test_template_allows_optional_automation_readme(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            (root / "automation/README.md").write_text(
                governed_note(
                    "automation-moc",
                    "meta-moc",
                    "moc",
                    body="# Automation\n\nPublic automation guidance.\n",
                    status="draft",
                ),
                encoding="utf-8",
            )

            self.assertEqual([], validate_notes(root))
            self.assertEqual([], validate_graph(root))
            self.assertEqual([], validate_template_content(root))

    def test_templates_are_content_neutral(self):
        template_root = ROOT / "00-meta/_templates"
        self.assertEqual(
            {
                "README.md": "templates-moc",
                "agent.md": "example-agent-template",
                "decision.md": "example-decision-template",
                "entity.md": "example-entity-template",
                "moc.md": "example-moc-template",
                "note.md": "example-note-template",
                "project.md": "example-project-template",
                "runbook.md": "example-runbook-template",
            },
            TEMPLATE_IDS,
        )
        self.assertEqual(
            sorted(template_root / name for name in TEMPLATE_FILES),
            sorted(template_root.glob("*.md")),
        )
        for name in TEMPLATE_FILES - {"README.md"}:
            path = template_root / name
            text = path.read_text(encoding="utf-8")
            self.assertIn("EXAMPLE:", text)
            self.assertIn("evidence", text.lower())
            note = parse_note(path)
            self.assertEqual(TEMPLATE_IDS[name], note.fields["id"])
            self.assertEqual("templates-moc", note.fields["parent"])
        self.assertEqual([], validate_template_content(ROOT))

    def test_managed_agent_roster_is_empty(self):
        roster = ROOT / "managed-agents/agents"
        entries = list(roster.iterdir())
        self.assertEqual([roster / ".gitkeep"], entries)
        self.assertTrue(entries[0].is_file())
        self.assertFalse(entries[0].is_symlink())
        self.assertEqual(0, entries[0].stat().st_size)
        self.assertEqual([], validate_template_content(ROOT))

    def test_personalized_mode_rejects_tokens_and_template_assertion(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))

            errors = validate_personalized_content(root)

            self.assertTrue(any("identity-token" in error for error in errors), errors)
            self.assertTrue(any("template-assertion" in error for error in errors), errors)
            self.assertFalse(any(token in "\n".join(errors) for token in IDENTITY_TOKENS))

    def test_personalized_mode_permits_evidence_backed_notes_and_agents(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            self.render_content_targets(root)
            (root / "01-self/evidence.md").write_text(
                governed_note("self-evidence", "self-moc"), encoding="utf-8"
            )
            (root / "managed-agents/agents/helper.md").write_text(
                governed_note("helper-agent", "managed-agents-moc", "agent"),
                encoding="utf-8",
            )

            self.assertEqual([], validate_personalized_content(root))

    def test_personalized_mode_retains_note_and_graph_validation(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            self.render_content_targets(root)
            (root / "01-self/malformed.md").write_text(
                "Malformed governed Markdown without frontmatter.\n",
                encoding="utf-8",
            )

            errors = validate_personalized_content(root)

            self.assertTrue(any(error.startswith("note-contract:") for error in errors), errors)
            self.assertTrue(any(error.startswith("graph-contract:") for error in errors), errors)

    def test_expected_paths_reject_symlink_bypass(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            target = root / "01-self/README.md"
            target.unlink()
            try:
                target.symlink_to(root / "02-family-household/README.md")
            except (NotImplementedError, OSError) as error:
                self.skipTest(f"symlinks unavailable: {error}")

            errors = validate_template_content(root)

            self.assertTrue(any("expected-path" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()
