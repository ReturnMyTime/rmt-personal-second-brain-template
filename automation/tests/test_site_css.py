import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class SiteCSSTest(unittest.TestCase):
    def test_text_and_focus_colors_meet_contrast_contract(self):
        css = (ROOT / "docs/assets/styles.css").read_text(encoding="utf-8")
        colors = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})", css))
        self.assertGreaterEqual(contrast(colors["accent-ink"], colors["paper"]), 4.5)
        self.assertGreaterEqual(
            contrast(colors["amber"], colors["evergreen-dark"]), 4.5
        )
        self.assertGreaterEqual(contrast(colors["paper"], colors["evergreen"]), 3.0)
        self.assertGreaterEqual(
            contrast(colors["paper"], colors["evergreen-dark"]), 3.0
        )
        self.assertGreaterEqual(
            contrast(colors["evergreen-dark"], colors["paper"]), 3.0
        )
        self.assertGreaterEqual(
            contrast(colors["evergreen-dark"], colors["amber"]), 3.0
        )
        for selector in (
            ".install > ol > li::before",
            ".section-folio",
            ".domain-ledger li > span",
        ):
            self.assertIn("color: var(--accent-ink)", css_rule(css, selector))
        focus = css_rule(css, ":focus-visible")
        self.assertIn("outline: 3px solid var(--paper)", focus)
        self.assertIn("box-shadow: 0 0 0 6px var(--evergreen-dark)", focus)

    def test_css_contains_hidden_and_min_content_containment_guards(self):
        css = (ROOT / "docs/assets/styles.css").read_text(encoding="utf-8")
        self.assertIn("display: none !important", css_declarations(css, "[hidden]"))
        for selector in (
            ".field-section > *",
            ".platform-runbook",
            ".platform-runbook > section",
            ".boundary-ledger > *",
            ".verification-strip > *",
        ):
            self.assertIn("min-width: 0", css_declarations(css, selector), selector)
        pre = css_rule(css, "pre")
        self.assertIn("min-width: 0", pre)
        self.assertIn("overflow-x: auto", pre)


def css_rule(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css, re.DOTALL)
    assert match is not None, selector
    return match.group(1)


def css_declarations(css, selector):
    for selector_group, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if selector in {item.strip() for item in selector_group.split(",")}:
            return declarations
    raise AssertionError(selector)


def contrast(first, second):
    def luminance(value):
        channels = [int(value[index : index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [
            channel / 12.92
            if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
            for channel in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


if __name__ == "__main__":
    unittest.main()
