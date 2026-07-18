"""Fail-closed validation for the zero-build GitHub Pages guide."""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from pathlib import Path

from automation.brain.generate import render_html_install
from automation.brain.site_html import (
    REQUIRED_VISIBLE_IDS,
    SiteHTML,
    parse_site_html,
    validate_html_policy,
)


DOMAIN_LABELS = (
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
EXPECTED_VARIABLES = ":root { --paper: #f3efe4; --paper-deep: #e5dcc8; --ink: #17211c; --evergreen: #174c3c; --evergreen-dark: #0d3328; --amber: #d88a1d; --line: #b9ad95; --max: 72rem; }"
APPROVED_CSS_SHA256 = "700c3210ee357c520a073bfc6aa3247d904f2313a8354686cbfa5188c5e798f3"
APPROVED_SCRIPT_SHA256 = "7774d6afcba51e12122c48e308f51d34eaf315a26c102f95ca50660d247950a5"
TRACKING_TOKENS = (
    "google-analytics",
    "googletagmanager",
    "gtag(",
    "mixpanel",
    "segment.io",
    "hotjar",
    "facebook pixel",
)
SCRIPT_DENYLIST = (
    "fetch(",
    "xmlhttprequest",
    "sendbeacon",
    "document.cookie",
    "localstorage",
    "sessionstorage",
    "websocket",
    "eventsource",
    "window.open",
    "innerhtml",
    "setattribute(\"hidden\"",
    "style.display",
    "aria-hidden",
    "eval(",
    "new function",
    "http://",
    "https://",
)


def validate_site(root: Path, contract: dict[str, object]) -> list[str]:
    """Return deterministic errors for an unsafe or incomplete Pages guide."""
    root = Path(root)
    errors: list[str] = []
    html_text = _read_regular_text(root / "docs/index.html", "site page", errors)
    css_text = _read_regular_text(
        root / "docs/assets/styles.css", "site stylesheet", errors
    )
    script_text = _read_regular_text(
        root / "docs/assets/app.js", "site script", errors
    )
    if html_text is None:
        return sorted(set(errors))

    parser = parse_site_html(html_text)
    errors.extend(parser.errors)
    policy_errors = validate_html_policy(parser, contract)
    approved_external = (
        contract.get("aoa_url"),
        contract.get("repository_url"),
        contract.get("template_url"),
    )
    external_targets = {
        attrs.get("href")
        for tag, attrs in parser.elements
        if tag == "a" and attrs.get("href") and not attrs["href"].startswith("#")
    }
    if all(target in approved_external for target in external_targets):
        policy_errors = [
            error
            for error in policy_errors
            if error != "html: external anchor is not approved"
        ]
    errors.extend(policy_errors)
    _validate_contract(html_text, parser, contract, errors)
    _validate_domains(parser, errors)
    _validate_assets(css_text, script_text, errors)
    if any(token in html_text.lower() for token in TRACKING_TOKENS):
        errors.append("html: tracking integration is not allowed")
    return sorted(set(errors))


def _validate_contract(
    html_text: str,
    parser: SiteHTML,
    contract: dict[str, object],
    errors: list[str],
) -> None:
    try:
        rendered = render_html_install(contract)
        required = [
            contract["headline"],
            contract["agent_command"],
            contract["windows_command"],
            contract["verify_command"],
            contract["success_line"],
            contract["gh_auth_login"],
            contract["gh_auth_status"],
            *contract["agent_prompt"],
        ]
        steps = contract["steps"]
        step_text = [step["title"] for step in steps]
        for step in steps:
            required.extend(step["instructions"])
        aoa_url = contract["aoa_url"]
        repository_url = contract["repository_url"]
        template_url = contract["template_url"]
    except (KeyError, TypeError, ValueError):
        errors.append("install contract: invalid contract supplied")
        return
    start = "<!-- install:v1:start -->\n"
    end = "<!-- install:v1:end -->"
    if html_text.count(start) != 1 or html_text.count(end) != 1:
        errors.append("install contract: exactly one marked block required")
    else:
        body = html_text.split(start, 1)[1].split(end, 1)[0]
        if body != rendered:
            errors.append("install contract: generated block has drifted")
    visible = " ".join(parser.text)
    if any(not isinstance(value, str) or value not in visible for value in required):
        errors.append("install contract: required visible content is missing")
    positions = [visible.find(value) for value in step_text]
    if any(position < 0 for position in positions) or positions != sorted(positions):
        errors.append("install contract: four steps are missing or out of order")
    ctas = [
        attrs
        for tag, attrs in parser.elements
        if tag == "a" and attrs.get("href") == aoa_url
    ]
    if not ctas or "Join AI Operators Academy" not in visible:
        errors.append("install contract: direct academy CTA is missing")
    repository_ctas = [
        attrs
        for tag, attrs in parser.elements
        if tag == "a" and attrs.get("href") == repository_url
    ]
    visible_repository_url = repository_url.removeprefix("https://")
    if not repository_ctas or visible_repository_url not in visible:
        errors.append("install contract: visible repository CTA is missing")
    template_ctas = [
        attrs
        for tag, attrs in parser.elements
        if tag == "a" and attrs.get("href") == template_url
    ]
    if len(template_ctas) != 1 or "Use this template" not in visible:
        errors.append("install contract: direct template CTA is missing")


def _validate_domains(parser: SiteHTML, errors: list[str]) -> None:
    visible = " ".join(parser.text)
    positions = [visible.find(label) for label in DOMAIN_LABELS]
    if (
        any(position < 0 for position in positions)
        or positions != sorted(positions)
        or any(visible.count(label) != 1 for label in DOMAIN_LABELS)
    ):
        errors.append("domain map: exact ordered thirteen-domain map required")
    lowered = visible.lower()
    if "secure vault" not in lowered or "secure pointer" not in lowered:
        errors.append("privacy boundary: vault and secure-pointer guidance required")


def _validate_assets(
    css_text: str | None, script_text: str | None, errors: list[str]
) -> None:
    if css_text is not None:
        if hashlib.sha256(css_text.encode("utf-8")).hexdigest() != APPROVED_CSS_SHA256:
            errors.append("css: asset bytes differ from the approved behavior")
        lowered = css_text.lower()
        if EXPECTED_VARIABLES not in css_text:
            errors.append("css: exact public palette variables required")
        if '--font-display: "Iowan Old Style"' not in css_text:
            errors.append("css: display font stack must begin with Iowan Old Style")
        if (
            '--font-body: "Avenir Next"' not in css_text
            or 'font-family: "Avenir Next"' not in css_text
        ):
            errors.append("css: body font stack must begin with Avenir Next")
        if (
            ":focus-visible" not in css_text
            or "outline: 3px solid var(--paper)" not in css_text
            or "box-shadow: 0 0 0 6px var(--evergreen-dark)" not in css_text
        ):
            errors.append("css: strong visible focus treatment required")
        if "@media (prefers-reduced-motion: reduce)" not in css_text:
            errors.append("css: reduced-motion treatment required")
        if not re.search(r"pre\s*\{[^}]*overflow-x:\s*auto", css_text, re.DOTALL):
            errors.append("css: code blocks need horizontal overflow")
        if "min-height: 2.75rem" not in css_text:
            errors.append("css: touch targets must be approximately 44px")
        hidden_targets = "|".join(sorted(REQUIRED_VISIBLE_IDS - {"main-content"}))
        if re.search(
            rf"#(?:{hidden_targets})[^{{]*\{{[^}}]*(?:display\s*:\s*none|visibility\s*:\s*hidden)",
            css_text,
            re.IGNORECASE | re.DOTALL,
        ):
            errors.append("css: required no-JavaScript content cannot be hidden")
        if "@import" in lowered or "url(" in lowered:
            errors.append("css: external or imported assets are not allowed")
    if script_text is not None:
        if hashlib.sha256(script_text.encode("utf-8")).hexdigest() != APPROVED_SCRIPT_SHA256:
            errors.append("script: asset bytes differ from the approved behavior")
        lowered = script_text.lower()
        if any(token in lowered for token in SCRIPT_DENYLIST + TRACKING_TOKENS):
            errors.append(
                "script: network, storage, tracking, or unsafe DOM behavior is not allowed"
            )
        if (
            'document.getElementById("agent-install-prompt")' not in script_text
            or 'document.getElementById("agent-copy-controls")' not in script_text
            or 'document.getElementById("copy-agent-prompt")' not in script_text
            or 'document.getElementById("agent-copy-status")' not in script_text
            or "clipboard.writeText" not in script_text
            or "addEventListener(\"click\"" not in script_text
            or "querySelector" in script_text
        ):
            errors.append("script: only local copy enhancement is expected")


def _read_regular_text(
    path: Path, label: str, errors: list[str]
) -> str | None:
    if not os.path.lexists(path) or path.is_symlink() or not path.is_file():
        errors.append(f"{label}: regular file required")
        return None
    try:
        text = path.read_bytes().decode("utf-8", "strict")
    except (OSError, UnicodeError):
        errors.append(f"{label}: readable UTF-8 required")
        return None
    if text.startswith("\ufeff") or _has_disallowed_control(text):
        errors.append(f"{label}: invalid text encoding or controls")
        return None
    return text


def _has_disallowed_control(value: str) -> bool:
    return any(
        unicodedata.category(character) == "Cc" and character not in "\n\r\t"
        for character in value
    )
