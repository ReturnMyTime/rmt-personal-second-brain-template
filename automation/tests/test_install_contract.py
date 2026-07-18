import html
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from automation.brain.generate import (
    load_install_contract,
    render_html_install,
    render_readme_install,
    replace_marked_block,
)


ROOT = Path(__file__).resolve().parents[2]
EXPECTED_STEP_ORDER = [
    "create-private",
    "clone",
    "agent-bootstrap",
    "verify",
]
DOMAIN_DIRECTORIES = [
    "00-meta",
    "01-self",
    "02-family-household",
    "03-health-wellness",
    "04-wealth-family-office",
    "05-home-assets",
    "06-relationships-community",
    "07-business-portfolio",
    "08-career-personal-brand",
    "09-lifestyle-experiences",
    "10-learning-knowledge",
    "11-administration-readiness",
    "12-integrations",
]


class InstallContractTest(unittest.TestCase):
    def test_install_contract_has_agent_first_flow(self):
        contract = load_install_contract(ROOT)

        self.assertEqual(
            "Build a private second brain your AI can actually operate.",
            contract["headline"],
        )
        self.assertEqual(
            "ReturnMyTime/rmt-personal-second-brain-template",
            contract["template_repo"],
        )
        self.assertEqual("private", contract["visibility"])
        self.assertEqual(
            "https://github.com/ReturnMyTime/rmt-personal-second-brain-template/generate",
            contract["template_url"],
        )
        self.assertEqual(
            "https://github.com/ReturnMyTime/rmt-personal-second-brain-template",
            contract["repository_url"],
        )
        self.assertEqual("gh auth login", contract["gh_auth_login"])
        self.assertEqual("gh auth status", contract["gh_auth_status"])
        self.assertEqual(
            'python3 automation/scripts/bootstrap.py --name "Your Name" --slug your-name',
            contract["agent_command"],
        )
        self.assertEqual(
            'py automation/scripts/bootstrap.py --name "Your Name" --slug your-name',
            contract["windows_command"],
        )
        self.assertEqual(
            "python3 automation/scripts/verify.py", contract["verify_command"]
        )
        self.assertEqual(
            "https://aoa.community/",
            contract["aoa_url"],
        )
        self.assertEqual(
            "OK: personalized private brain passes all verification gates.",
            contract["success_line"],
        )
        self.assertIsInstance(contract["agent_prompt"], list)
        self.assertTrue(contract["agent_prompt"])
        prompt = " ".join(contract["agent_prompt"]).lower()
        self.assertIn("github cli", prompt)
        self.assertIn("gh auth status", prompt)
        self.assertIn("gh auth login", prompt)
        self.assertIn("ask", prompt)
        self.assertIn("only", prompt)
        self.assertIn("preferred name and slug", prompt)
        self.assertEqual(EXPECTED_STEP_ORDER, [step["id"] for step in contract["steps"]])
        agent_step = next(step for step in contract["steps"] if step["id"] == "agent-bootstrap")
        self.assertEqual(
            [
                "Give the copy-ready prompt above to the agent. Provide your preferred name and slug when it asks."
            ],
            agent_step["instructions"],
        )

    def test_readme_and_pages_install_contract_is_reproducible(self):
        contract = load_install_contract(ROOT)
        readme_render = render_readme_install(contract)
        html_render = render_html_install(contract)

        self.assertEqual(readme_render, render_readme_install(contract))
        self.assertEqual(html_render, render_html_install(contract))
        self.assertTrue(readme_render.endswith("\n"))
        self.assertTrue(html_render.endswith("\n"))
        self.assertNotIn("\r", readme_render + html_render)
        self.assertIn('id="agent-install-prompt"', html_render)
        self.assertNotIn('id="agent-install-prompt"', readme_render)
        for value in (
            contract["headline"],
            contract["agent_command"],
            contract["windows_command"],
            contract["verify_command"],
            contract["aoa_url"],
            contract["repository_url"],
            contract["template_url"],
            contract["gh_auth_login"],
            contract["gh_auth_status"],
            contract["success_line"],
        ):
            self.assertIn(value, readme_render)
            self.assertIn(html.escape(value, quote=True), html_render)

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(readme_render, readme)
        self.assertIn("GitHub account", readme)
        self.assertIn(
            "no additional database or hosted-retrieval vendor is required",
            readme,
        )
        self.assertNotIn("no vendor account is required", readme)
        self.assertIn("GitHub CLI", readme)
        self.assertIn("gh auth login", readme)
        self.assertIn("gh auth status", readme)
        automation_readme = (ROOT / "automation/README.md").read_text(encoding="utf-8")
        self.assertIn("GitHub CLI", automation_readme)
        self.assertIn("gh auth login", automation_readme)
        self.assertIn("gh auth status", automation_readme)
        fixture = "<main>\n<!-- install:v1:start -->\nstale\n<!-- install:v1:end -->\n</main>\n"
        replaced = replace_marked_block(fixture, "install:v1", html_render)
        self.assertIn(html_render, replaced)
        self.assertEqual(replaced, replace_marked_block(replaced, "install:v1", html_render))

        result = subprocess.run(
            [sys.executable, "automation/scripts/render-install-docs.py", "--check"],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_agents_contract_routes_every_domain(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        for directory in DOMAIN_DIRECTORIES:
            self.assertEqual(1, text.count(f"`{directory}/`"), directory)
        self.assertIn("GitHub", text)
        self.assertIn("database", text.lower())
        self.assertIn("never commit or push", text.lower())
        self.assertIn(
            "no managed-agent roster entry may be added or expanded without explicit human authorization",
            text.lower(),
        )
        self.assertIn("identity|allowed-prefixes", text)
        self.assertNotIn("Planned bootstrap surface", text)
        self.assertNotIn("Planned verification surface", text)
        self.assertIn(
            '`python3 automation/scripts/bootstrap.py --name "Your Name" --slug your-name`',
            text,
        )
        self.assertIn("`python3 automation/scripts/verify.py`", text)

    def test_loader_rejects_missing_unknown_and_wrong_shapes(self):
        contract = load_install_contract(ROOT)
        mutations = []
        missing = dict(contract)
        missing.pop("headline")
        mutations.append(missing)
        unknown = dict(contract)
        unknown["extra"] = "not allowed"
        mutations.append(unknown)
        wrong_prompt = dict(contract)
        wrong_prompt["agent_prompt"] = "not an array"
        mutations.append(wrong_prompt)
        wrong_steps = dict(contract)
        wrong_steps["steps"] = list(reversed(contract["steps"]))
        mutations.append(wrong_steps)

        for payload in mutations:
            with self.subTest(payload=payload):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    (root / "docs").mkdir()
                    (root / "docs/install-contract.json").write_text(
                        json.dumps(payload), encoding="utf-8"
                    )
                    with self.assertRaises(ValueError):
                        load_install_contract(root)

    def test_loader_rejects_duplicate_keys_without_echoing_values(self):
        original = (ROOT / "docs/install-contract.json").read_text(encoding="utf-8")
        payloads = (
            original.replace(
                "{\n",
                '{\n  "headline": "do-not-echo-root",\n',
                1,
            ),
            original.replace(
                '"id": "create-private",',
                '"id": "do-not-echo-step",\n      "id": "create-private",',
                1,
            ),
        )
        for payload in payloads:
            with self.subTest(payload=payload[:30]):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    (root / "docs").mkdir()
                    (root / "docs/install-contract.json").write_text(
                        payload, encoding="utf-8"
                    )
                    with self.assertRaises(ValueError) as caught:
                        load_install_contract(root)
                    self.assertNotIn("do-not-echo", str(caught.exception))

    def test_renderers_reject_marker_fence_and_control_injection(self):
        contract = load_install_contract(ROOT)
        attacks = (
            ("agent_prompt", "<!-- install:v1:start -->"),
            ("agent_prompt", "```injected"),
            ("agent_prompt", "~~~injected"),
            ("agent_prompt", "line\n<!-- install:v1:end -->"),
            ("title", "unsafe\x00title"),
            ("instruction", "install:v1"),
        )
        for location, injected in attacks:
            with self.subTest(location=location, injected=repr(injected)):
                altered = json.loads(json.dumps(contract))
                if location == "agent_prompt":
                    altered["agent_prompt"][0] = injected
                elif location == "title":
                    altered["steps"][0]["title"] = injected
                else:
                    altered["steps"][0]["instructions"][0] = injected
                for renderer in (render_readme_install, render_html_install):
                    with self.assertRaises(ValueError) as caught:
                        renderer(altered)
                    self.assertNotIn(injected, str(caught.exception))

    def test_pages_target_is_unconditionally_required_without_mutation(self):
        for omit_validator in (False, True):
            with self.subTest(omit_validator=omit_validator), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "repository"

                def omit_pages(source, names):
                    relative = Path(source).relative_to(ROOT)
                    ignored = {name for name in names if name in {".git", "__pycache__"}}
                    if relative == Path("docs") and "index.html" in names:
                        ignored.add("index.html")
                    if (
                        omit_validator
                        and relative == Path("automation/brain")
                        and "site.py" in names
                    ):
                        ignored.add("site.py")
                    return ignored

                shutil.copytree(ROOT, root, ignore=omit_pages)
                readme = root / "README.md"
                readme.write_text(
                    replace_marked_block(
                        readme.read_text(encoding="utf-8"),
                        "install:v1",
                        "stale\n",
                    ),
                    encoding="utf-8",
                )
                before = readme.read_bytes()
                for arguments in (("--check",), ()):
                    result = subprocess.run(
                        [
                            sys.executable,
                            "automation/scripts/render-install-docs.py",
                            *arguments,
                        ],
                        cwd=root,
                        text=True,
                        capture_output=True,
                    )
                    self.assertNotEqual(0, result.returncode)
                    self.assertIn(
                        "required documentation target is missing: index.html",
                        result.stderr,
                    )
                    self.assertEqual(before, readme.read_bytes())

    def test_renderer_validates_every_target_before_any_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            readme = root / "README.md"
            stale = replace_marked_block(
                readme.read_text(encoding="utf-8"), "install:v1", "stale\n"
            )
            readme.write_text(stale, encoding="utf-8")
            before = readme.read_bytes()
            (root / "automation/brain/site.py").touch()
            (root / "docs/index.html").write_text(
                "<!-- install:v1:start -->\nmalformed\n", encoding="utf-8"
            )

            for arguments in (("--check",), ()):
                result = subprocess.run(
                    [
                        sys.executable,
                        "automation/scripts/render-install-docs.py",
                        *arguments,
                    ],
                    cwd=root,
                    text=True,
                    capture_output=True,
                )

                self.assertNotEqual(0, result.returncode)
                self.assertEqual(before, readme.read_bytes())

    def test_marked_block_replacement_fails_closed(self):
        valid = "before\n<!-- install:v1:start -->\nold\n<!-- install:v1:end -->\nafter\n"
        self.assertEqual(
            "before\n<!-- install:v1:start -->\nnew\n<!-- install:v1:end -->\nafter\n",
            replace_marked_block(valid, "install:v1", "new\n"),
        )
        invalid = (
            "no markers",
            valid + valid,
            "<!-- install:v1:end -->\n<!-- install:v1:start -->\n",
            "<!-- install:v1:start -->\n",
        )
        for text in invalid:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    replace_marked_block(text, "install:v1", "new\n")


if __name__ == "__main__":
    unittest.main()
