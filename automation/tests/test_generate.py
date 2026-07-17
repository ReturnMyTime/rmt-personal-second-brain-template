import shutil
import tempfile
import unittest
from pathlib import Path

from automation.brain.generate import render_llms, write_generated


ROOT = Path(__file__).resolve().parents[2]


class DiscoveryGenerationTest(unittest.TestCase):
    def test_llms_index_is_reproducible(self):
        first = render_llms(ROOT)
        second = render_llms(ROOT)

        self.assertEqual(first, second)
        self.assertEqual((ROOT / "llms.txt").read_bytes(), first)
        self.assertTrue(first.endswith(b"\n"))
        self.assertNotIn(b"\r", first)
        self.assertNotIn(str(ROOT).encode(), first)

        text = first.decode("utf-8")
        records = [line for line in text.splitlines() if line.startswith("- {")]
        ids = [line.split('"id":"', 1)[1].split('"', 1)[0] for line in records]
        self.assertEqual(sorted(ids), ids)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn('"path":"automation/README.md"', text)
        for forbidden in ('"tags":', '"owner":', '"created":', '"updated":', '"body":'):
            self.assertNotIn(forbidden, text)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            note = root / "01-self/README.md"
            note.write_text(
                note.read_text(encoding="utf-8")
                + "\nBODY-SENTINEL-NEVER-INDEX\n",
                encoding="utf-8",
            )
            self.assertNotIn(b"BODY-SENTINEL-NEVER-INDEX", render_llms(root))

    def test_render_rejects_duplicate_malformed_and_symlinked_notes(self):
        cases = ("duplicate", "malformed", "symlink")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "brain"
                shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
                if case == "duplicate":
                    source = root / "01-self/README.md"
                    (root / "duplicate.md").write_bytes(source.read_bytes())
                elif case == "malformed":
                    (root / "broken.md").write_text("not frontmatter\n", encoding="utf-8")
                else:
                    (root / "linked.md").symlink_to(root / "01-self/README.md")

                with self.assertRaises(ValueError):
                    render_llms(root)

    def test_write_generated_is_idempotent_and_validates_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "brain"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git"))
            (root / "llms.txt").write_text("drift\n", encoding="utf-8")

            changed = write_generated(root)
            self.assertEqual(("llms.txt",), changed)
            self.assertEqual((), write_generated(root))

            before = (root / "llms.txt").read_bytes()
            (root / "broken.md").write_text("not frontmatter\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                write_generated(root)
            self.assertEqual(before, (root / "llms.txt").read_bytes())


if __name__ == "__main__":
    unittest.main()
