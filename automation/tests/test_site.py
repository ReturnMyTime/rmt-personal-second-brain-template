import shutil
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from automation.brain.generate import load_install_contract, render_html_install
from automation.brain.site import validate_site


ROOT = Path(__file__).resolve().parents[2]
DOMAINS = (
    "00 Meta",
    "01 Self",
    "02 Family & Household",
    "03 Health & Wellness",
    "04 Wealth & Family Office",
    "05 Home & Assets",
    "06 Relationships & Community",
    "07 Business Portfolio",
    "08 Career & Personal Brand",
    "09 Lifestyle & Experiences",
    "10 Learning & Knowledge",
    "11 Administration & Readiness",
    "12 Integrations",
)
CSP = "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'none'; font-src 'none'; img-src 'none'; media-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'"
TEMPLATE_URL = "https://github.com/ReturnMyTime/rmt-personal-second-brain-template/generate"
REPOSITORY_URL = "https://github.com/ReturnMyTime/rmt-personal-second-brain-template"


class PageProbe(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        if data.strip():
            self.text.append(data.strip())


def page_probe(root=ROOT):
    probe = PageProbe()
    probe.feed((root / "docs/index.html").read_text(encoding="utf-8"))
    return probe


class SiteTest(unittest.TestCase):
    def test_pages_has_required_accessibility_structure(self):
        contract = load_install_contract(ROOT)
        self.assertEqual([], validate_site(ROOT, contract))
        probe = page_probe()
        self.assertEqual(1, sum(tag == "main" for tag, _ in probe.tags))
        self.assertEqual(1, sum(tag == "h1" for tag, _ in probe.tags))
        self.assertTrue(
            any(
                tag == "a" and attrs.get("href") == "#main-content"
                for tag, attrs in probe.tags
            )
        )
        self.assertTrue(
            any(tag == "nav" and attrs.get("aria-label") for tag, attrs in probe.tags)
        )
        buttons = [attrs for tag, attrs in probe.tags if tag == "button"]
        self.assertTrue(buttons)
        self.assertTrue(all(attrs.get("type") == "button" for attrs in buttons))
        csp = [
            attrs
            for tag, attrs in probe.tags
            if tag == "meta"
            and (attrs.get("http-equiv") or "").lower() == "content-security-policy"
        ]
        self.assertEqual([{"http-equiv": "Content-Security-Policy", "content": CSP}], csp)

    def test_pages_works_without_javascript(self):
        probe = page_probe()
        required_ids = {"manual-setup", "mac-linux", "windows", "troubleshooting"}
        sections = {
            attrs.get("id"): attrs
            for tag, attrs in probe.tags
            if tag in {"section", "div", "article"} and attrs.get("id")
        }
        self.assertTrue(required_ids <= set(sections))
        for section_id in required_ids:
            self.assertNotIn("hidden", sections[section_id])
            self.assertNotEqual("true", sections[section_id].get("aria-hidden"))
        copy_control = next(
            attrs
            for tag, attrs in probe.tags
            if tag == "div" and attrs.get("id") == "agent-copy-controls"
        )
        self.assertIn("hidden", copy_control)
        visible_text = " ".join(probe.text)
        for value in (
            contract_value(load_install_contract(ROOT), "agent_command"),
            contract_value(load_install_contract(ROOT), "windows_command"),
            "Manual setup",
            "Troubleshooting",
        ):
            self.assertIn(value, visible_text)

    def test_pages_uses_direct_aoa_cta(self):
        contract = load_install_contract(ROOT)
        probe = page_probe()
        aoa_links = [
            attrs
            for tag, attrs in probe.tags
            if tag == "a" and attrs.get("href") == contract["aoa_url"]
        ]
        self.assertGreaterEqual(len(aoa_links), 2)
        self.assertTrue(
            any("Join AI Operators Academy" in text for text in probe.text)
        )

    def test_pages_has_visible_repository_homepage_cta(self):
        contract = load_install_contract(ROOT)
        probe = page_probe()
        repository_url = contract.get("repository_url")
        errors = []
        if repository_url != REPOSITORY_URL:
            errors.append("install contract: repository_url is missing")
        if not any(
            tag == "a" and attrs.get("href") == repository_url
            for tag, attrs in probe.tags
        ):
            errors.append("pages: repository homepage link is missing")
        if "Install the free private knowledge base" not in " ".join(probe.text):
            errors.append("pages: visible repository CTA is missing")
        self.assertEqual([], errors)

    def test_pages_has_visible_direct_use_template_cta_without_javascript(self):
        contract = load_install_contract(ROOT)
        probe = page_probe()
        template_links = [
            attrs
            for tag, attrs in probe.tags
            if tag == "a" and attrs.get("href") == TEMPLATE_URL
        ]
        self.assertEqual(TEMPLATE_URL, contract["template_url"])
        self.assertEqual(1, len(template_links))
        self.assertIn("Use this template", " ".join(probe.text))
        self.assertEqual([], validate_site(ROOT, contract))

    def test_site_rejects_missing_or_redirected_template_cta(self):
        contract = load_install_contract(ROOT)
        for replacement in ("#top", "https://example.test/"):
            with self.subTest(
                replacement=replacement
            ), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(ROOT / "docs", root / "docs")
                page = root / "docs/index.html"
                page.write_text(
                    page.read_text(encoding="utf-8").replace(
                        TEMPLATE_URL, replacement, 1
                    ),
                    encoding="utf-8",
                )
                errors = validate_site(root, contract)
                self.assertIn("install contract: direct template CTA is missing", errors)
                self.assertEqual(sorted(errors), errors)

    def test_site_rejects_missing_or_redirected_repository_cta(self):
        contract = load_install_contract(ROOT)
        for replacement in ("#top", "https://example.test/"):
            with self.subTest(
                replacement=replacement
            ), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(ROOT / "docs", root / "docs")
                page = root / "docs/index.html"
                page.write_text(
                    page.read_text(encoding="utf-8").replace(
                        REPOSITORY_URL, replacement, 1
                    ),
                    encoding="utf-8",
                )
                errors = validate_site(root, contract)
                self.assertIn(
                    "install contract: visible repository CTA is missing",
                    errors,
                )
                if replacement == "https://example.test/":
                    self.assertIn("html: external anchor is not approved", errors)
                self.assertEqual(sorted(errors), errors)

    def test_pages_has_no_tracking_or_forms(self):
        probe = page_probe()
        self.assertFalse(any(tag == "form" for tag, _ in probe.tags))
        scripts = [attrs for tag, attrs in probe.tags if tag == "script"]
        self.assertEqual([{"src": "assets/app.js", "defer": None}], scripts)
        javascript = (ROOT / "docs/assets/app.js").read_text(encoding="utf-8").lower()
        for forbidden in (
            "fetch(",
            "xmlhttprequest",
            "sendbeacon",
            "document.cookie",
            "localstorage",
            "sessionstorage",
            "websocket",
            "analytics",
            "pixel",
        ):
            self.assertNotIn(forbidden, javascript)

    def test_copy_enhancement_is_progressive_and_governed(self):
        probe = page_probe()
        elements = {(tag, attrs.get("id")): attrs for tag, attrs in probe.tags}
        group = elements[("div", "agent-copy-controls")]
        self.assertIn("hidden", group)
        self.assertEqual("group", group.get("role"))
        self.assertEqual("Agent prompt copy controls", group.get("aria-label"))
        button = elements[("button", "copy-agent-prompt")]
        self.assertEqual("button", button.get("type"))
        self.assertEqual("agent-copy-status", button.get("aria-describedby"))
        status = elements[("span", "agent-copy-status")]
        self.assertEqual("status", status.get("role"))
        self.assertEqual("polite", status.get("aria-live"))
        self.assertEqual("true", status.get("aria-atomic"))
        self.assertIn(("code", "agent-install-prompt"), elements)

        javascript = (ROOT / "docs/assets/app.js").read_text(encoding="utf-8")
        for element_id in (
            "agent-copy-controls",
            "copy-agent-prompt",
            "agent-copy-status",
            "agent-install-prompt",
        ):
            self.assertIn(f'document.getElementById("{element_id}")', javascript)
        self.assertNotIn("querySelector", javascript)
        self.assertIn("const clipboard = navigator.clipboard", javascript)
        self.assertIn("clipboard.writeText", javascript)
        self.assertGreaterEqual(javascript.count("try {"), 2)
        self.assertIn("if (!control || !button || !status || !target", javascript)

    def test_site_contains_exact_contract_and_domain_map(self):
        contract = load_install_contract(ROOT)
        html = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        start = "<!-- install:v1:start -->\n"
        end = "<!-- install:v1:end -->"
        rendered = html.split(start, 1)[1].split(end, 1)[0]
        self.assertEqual(render_html_install(contract), rendered)

        visible_text = " ".join(page_probe().text)
        positions = [visible_text.index(domain) for domain in DOMAINS]
        self.assertEqual(sorted(positions), positions)
        self.assertEqual(len(DOMAINS), sum(visible_text.count(domain) for domain in DOMAINS))
        self.assertIn("secure vault", visible_text.lower())
        self.assertIn("secure pointer", visible_text.lower())

    def test_site_validator_fails_closed_on_active_content_and_injection(self):
        contract = load_install_contract(ROOT)
        mutations = (
            ("duplicate-id", 'id="main-content"', 'id="main-content" id="main-content"'),
            ("inline-handler", '<body>', '<body onclick="alert(1)">'),
            ("javascript-url", 'href="#main-content"', 'href="javascript:alert(1)"'),
            ("external-script", 'src="assets/app.js"', 'src="https://example.test/app.js"'),
            ("form", '<footer', '<form></form><footer'),
            (
                "copy-target",
                'id="agent-install-prompt"',
                'id="wrong-install-prompt"',
            ),
        )
        for label, old, new in mutations:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(ROOT / "docs", root / "docs")
                page = root / "docs/index.html"
                page.write_text(
                    page.read_text(encoding="utf-8").replace(old, new, 1),
                    encoding="utf-8",
                )
                self.assertTrue(validate_site(root, contract))

    def test_site_rejects_external_resources_refresh_and_broken_fragments(self):
        contract = load_install_contract(ROOT)
        mutations = (
            ("base", "<title>", '<base href="https://example.test/"><title>'),
            (
                "refresh",
                "<title>",
                '<meta http-equiv="refresh" content="0;url=https://example.test"><title>',
            ),
            (
                "cookie-meta",
                "<title>",
                '<meta http-equiv="set-cookie" content="preference=value"><title>',
            ),
            (
                "processing-instruction",
                "<title>",
                '<?xml-stylesheet href="https://example.test/x.css"?><title>',
            ),
            (
                "audio",
                "</main>",
                '<audio src="https://example.test/a.mp3" autoplay></audio></main>',
            ),
            (
                "media-poster",
                "</main>",
                '<video poster="https://example.test/p.jpg"></video></main>',
            ),
            (
                "remote-anchor",
                "</main>",
                '<a href="https://example.test/">remote</a></main>',
            ),
            (
                "resource-attribute",
                "</main>",
                '<div background="https://example.test/p.jpg"></div></main>',
            ),
            (
                "broken-fragment",
                'href="#domain-map"',
                'href="#missing-domain"',
            ),
            (
                "hidden-required",
                'id="domain-map" aria-labelledby=',
                'id="domain-map" hidden aria-labelledby=',
            ),
            (
                "hidden-ancestor",
                '<main id="main-content">',
                '<main id="main-content" inert>',
            ),
        )
        for label, old, new in mutations:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(ROOT / "docs", root / "docs")
                page = root / "docs/index.html"
                page.write_text(
                    page.read_text(encoding="utf-8").replace(old, new, 1),
                    encoding="utf-8",
                )
                errors = validate_site(root, contract)
                self.assertTrue(errors)
                self.assertEqual(sorted(errors), errors)

    def test_hidden_inner_content_cannot_satisfy_visible_contracts(self):
        contract = load_install_contract(ROOT)
        mutations = (
            (
                "hidden-domain-ledger",
                '<ol class="domain-ledger">',
                '<ol class="domain-ledger" aria-hidden="true">',
                "domain map: exact ordered thirteen-domain map required",
            ),
            (
                "hidden-safety-guidance",
                '<div class="boundary-ledger">',
                '<div class="boundary-ledger" inert>',
                "privacy boundary: vault and secure-pointer guidance required",
            ),
        )
        for label, old, new, expected in mutations:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(ROOT / "docs", root / "docs")
                page = root / "docs/index.html"
                page.write_text(
                    page.read_text(encoding="utf-8").replace(old, new, 1),
                    encoding="utf-8",
                )
                errors = validate_site(root, contract)
                self.assertIn(expected, errors)
                self.assertEqual(sorted(errors), errors)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "docs", root / "docs")
            page = root / "docs/index.html"
            prompt_line = "Set up this repository as my private personal second brain."
            text = page.read_text(encoding="utf-8").replace(
                prompt_line,
                "Prompt line removed from visible content.",
                1,
            )
            text = text.replace(
                "<title>Personal Second Brain — Get Started</title>",
                f"<title>{prompt_line}</title>",
                1,
            )
            page.write_text(text, encoding="utf-8")
            errors = validate_site(root, contract)
            self.assertIn(
                "install contract: required visible content is missing",
                errors,
            )

    def test_csp_and_document_structure_are_ordered_trust_boundaries(self):
        contract = load_install_contract(ROOT)
        csp_meta = (
            '<meta http-equiv="Content-Security-Policy" '
            f'content="{CSP}">'
        )

        def csp_in_body(text):
            return text.replace(f"  {csp_meta}\n", "", 1).replace(
                "<body>",
                f"<body>\n  {csp_meta}",
                1,
            )

        def csp_after_stylesheet(text):
            return text.replace(f"  {csp_meta}\n", "", 1).replace(
                '  <link rel="stylesheet" href="assets/styles.css">',
                '  <link rel="stylesheet" href="assets/styles.css">\n  ' + csp_meta,
                1,
            )

        def body_before_head(text):
            return text.replace(
                '<html lang="en">\n<head>',
                '<html lang="en">\n<body>\n<head>',
                1,
            ).replace("</head>\n<body>", "</head>", 1)

        mutations = (
            ("csp-in-body", csp_in_body, "html: CSP must be a direct head child before resources"),
            ("csp-after-resource", csp_after_stylesheet, "html: CSP must be a direct head child before resources"),
            ("body-before-head", body_before_head, "html: head and body must be ordered direct html children"),
        )
        for label, mutation, expected in mutations:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(ROOT / "docs", root / "docs")
                page = root / "docs/index.html"
                page.write_text(
                    mutation(page.read_text(encoding="utf-8")),
                    encoding="utf-8",
                )
                errors = validate_site(root, contract)
                self.assertIn(expected, errors)
                self.assertEqual(sorted(errors), errors)

    def test_site_validator_reports_missing_and_invalid_assets(self):
        contract = load_install_contract(ROOT)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "docs", root / "docs")
            (root / "docs/assets/styles.css").unlink()
            first = validate_site(root, contract)
            second = validate_site(root, contract)
            self.assertTrue(first)
            self.assertEqual(sorted(first), first)
            self.assertEqual(first, second)

    def test_site_validator_rejects_default_hiding_and_active_page_changes(self):
        contract = load_install_contract(ROOT)
        mutations = (
            (
                "docs/assets/styles.css",
                "\n#manual-setup { display: none; }\n",
                "css: asset bytes differ from the approved behavior",
            ),
            (
                "docs/assets/styles.css",
                "\n.install { display: none; }\n",
                "css: asset bytes differ from the approved behavior",
            ),
            (
                "docs/assets/app.js",
                '\ndocument.querySelector("#manual-setup").hidden = true;\n',
                "script: asset bytes differ from the approved behavior",
            ),
            (
                "docs/assets/app.js",
                '\ndocument.querySelector("main").remove();\n',
                "script: asset bytes differ from the approved behavior",
            ),
            (
                "docs/assets/app.js",
                '\nwindow.location.assign("#academy");\n',
                "script: asset bytes differ from the approved behavior",
            ),
        )
        for relative, injection, expected in mutations:
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(ROOT / "docs", root / "docs")
                path = root / relative
                path.write_text(
                    path.read_text(encoding="utf-8") + injection,
                    encoding="utf-8",
                )
                errors = validate_site(root, contract)
                self.assertTrue(errors)
                self.assertEqual(sorted(errors), errors)
                self.assertIn(expected, errors)

def contract_value(contract, key):
    value = contract[key]
    assert isinstance(value, str)
    return value


if __name__ == "__main__":
    unittest.main()
