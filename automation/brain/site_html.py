"""Strict HTML parsing and structural policy for the public Pages guide."""

from __future__ import annotations

import unicodedata
from html.parser import HTMLParser


CSP = "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'none'; font-src 'none'; img-src 'none'; media-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'"
REQUIRED_VISIBLE_IDS = frozenset(
    "main-content install-heading agent-install-prompt domain-map domain-heading "
    "safety-boundary safety-heading manual-setup manual-heading mac-linux windows "
    "troubleshooting academy".split()
)
VOID_TAGS = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)
ALLOWED_ATTRIBUTES = {
    "html": frozenset("lang".split()),
    "head": frozenset(),
    "meta": frozenset("charset name http-equiv content".split()),
    "title": frozenset(),
    "link": frozenset("rel href".split()),
    "script": frozenset("src defer".split()),
    "body": frozenset(),
    "a": frozenset("class href aria-label".split()),
    "header": frozenset("class".split()),
    "span": frozenset("class id role aria-hidden aria-live aria-atomic".split()),
    "nav": frozenset("aria-label".split()),
    "div": frozenset("class id role aria-hidden aria-label hidden".split()),
    "main": frozenset("id".split()),
    "p": frozenset("class".split()),
    "section": frozenset("class id aria-labelledby".split()),
    "h1": frozenset("id".split()),
    "h2": frozenset("id".split()),
    "h3": frozenset("id".split()),
    "pre": frozenset(),
    "code": frozenset("id".split()),
    "ol": frozenset("class".split()),
    "ul": frozenset(),
    "li": frozenset(),
    "strong": frozenset(),
    "button": frozenset("id type aria-describedby".split()),
    "small": frozenset(),
    "dl": frozenset("class".split()),
    "dt": frozenset(),
    "dd": frozenset(),
    "footer": frozenset("class id".split()),
}
RESOURCE_ATTRIBUTES = frozenset(
    "href src srcset poster data action formaction background ping manifest cite "
    "longdesc profile xlink:href".split()
)


class SiteHTML(HTMLParser):
    """Record strict structure, ancestry, visibility, and visible body text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.errors: list[str] = []
        self.elements: list[tuple[str, dict[str, str | None]]] = []
        self.parents: list[str | None] = []
        self.stack: list[str] = []
        self.text: list[str] = []
        self.inline_script: list[str] = []
        self.ids: list[str] = []
        self.visibility_by_id: dict[str, bool] = {}
        self.ancestors_by_id: dict[str, tuple[str, ...]] = {}
        self.hidden_stack: list[bool] = []
        self.id_stack: list[str | None] = []
        self.declarations: list[str] = []

    def handle_decl(self, declaration: str) -> None:
        self.declarations.append(declaration.lower())

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        tag = tag.lower()
        names = [name.lower() for name, _ in attrs]
        if len(names) != len(set(names)):
            self.errors.append(f"html: duplicate attribute on {tag}")
        attributes = {name.lower(): value for name, value in attrs}
        self.elements.append((tag, attributes))
        self.parents.append(self.stack[-1] if self.stack else None)
        allowed = ALLOWED_ATTRIBUTES.get(tag)
        if allowed is None:
            self.errors.append(f"html: element {tag} is not allowed")
        elif not set(attributes) <= allowed:
            self.errors.append(f"html: unsupported attribute on {tag}")
        hidden = (
            (self.hidden_stack[-1] if self.hidden_stack else False)
            or "hidden" in attributes
            or "inert" in attributes
            or (attributes.get("aria-hidden") or "").lower() == "true"
        )
        element_id = attributes.get("id")
        if element_id:
            self.ids.append(element_id)
            self.visibility_by_id[element_id] = hidden
            self.ancestors_by_id[element_id] = tuple(
                ancestor for ancestor in self.id_stack if ancestor
            )
        for name, value in attributes.items():
            lowered = (value or "").strip().lower()
            if name.startswith("on"):
                self.errors.append(f"html: inline event handler on {tag}")
            if name == "style":
                self.errors.append(f"html: inline style on {tag}")
            if name in RESOURCE_ATTRIBUTES and lowered.startswith("javascript:"):
                self.errors.append(f"html: javascript URL on {tag}")
            if _has_disallowed_control(value or ""):
                self.errors.append(f"html: control character in {tag} attribute")
        if tag not in VOID_TAGS:
            self.stack.append(tag)
            self.hidden_stack.append(hidden)
            self.id_stack.append(element_id)

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in VOID_TAGS or not self.stack or self.stack[-1] != tag:
            self.errors.append(f"html: mismatched closing tag {tag}")
            return
        self.stack.pop()
        self.hidden_stack.pop()
        self.id_stack.pop()

    def handle_data(self, data: str) -> None:
        if _has_disallowed_control(data):
            self.errors.append("html: control character in text")
        if self.stack and self.stack[-1] == "script":
            if data.strip():
                self.inline_script.append(data.strip())
            return
        if self.hidden_stack and self.hidden_stack[-1]:
            return
        if any(tag in {"head", "style", "template"} for tag in self.stack):
            return
        normalized = " ".join(data.split())
        if normalized:
            self.text.append(normalized)

    def unknown_decl(self, data: str) -> None:
        self.errors.append("html: unknown declaration")

    def handle_pi(self, data: str) -> None:
        self.errors.append("html: processing instructions are not allowed")


def parse_site_html(text: str) -> SiteHTML:
    """Parse one complete document and record fail-closed syntax errors."""
    parser = SiteHTML()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        parser.errors.append("site page: HTML parser failed")
    if parser.stack:
        parser.errors.append("html: unclosed elements")
    if parser.rawdata:
        parser.errors.append("html: incomplete token")
    if parser.declarations != ["doctype html"]:
        parser.errors.append("html: exactly one HTML doctype required")
    if any(parser.ids.count(item) > 1 for item in parser.ids):
        parser.errors.append("html: duplicate IDs are not allowed")
    return parser


def validate_html_policy(
    parser: SiteHTML, contract: dict[str, object]
) -> list[str]:
    """Validate structural, accessibility, copy, CSP, and resource policy."""
    errors: list[str] = []
    _validate_document_structure(parser, errors)
    _validate_landmarks(parser, errors)
    _validate_copy_contract(parser, errors)
    _validate_resources(parser, contract, errors)
    return errors


def _validate_document_structure(parser: SiteHTML, errors: list[str]) -> None:
    tags = [tag for tag, _ in parser.elements]
    roots = [tag for (tag, _), parent in zip(parser.elements, parser.parents, strict=True) if parent is None]
    html_children = [tag for (tag, _), parent in zip(parser.elements, parser.parents, strict=True) if parent == "html"]
    if tags.count("html") != 1 or roots != ["html"]:
        errors.append("html: exactly one root html element required")
    if tags.count("head") != 1 or tags.count("body") != 1 or html_children != ["head", "body"]:
        errors.append("html: head and body must be ordered direct html children")


def _validate_landmarks(parser: SiteHTML, errors: list[str]) -> None:
    tags = [tag for tag, _ in parser.elements]
    if tags.count("main") != 1:
        errors.append("accessibility: exactly one main required")
    if tags.count("h1") != 1:
        errors.append("accessibility: exactly one h1 required")
    skip_links = [
        attrs
        for tag, attrs in parser.elements
        if tag == "a" and attrs.get("href") == "#main-content"
    ]
    if len(skip_links) != 1:
        errors.append("accessibility: one skip link to main-content required")
    navs = [attrs for tag, attrs in parser.elements if tag == "nav"]
    if not navs or any(not attrs.get("aria-label") for attrs in navs):
        errors.append("accessibility: every navigation landmark needs a label")
    if not REQUIRED_VISIBLE_IDS <= set(parser.ids):
        errors.append("accessibility: required visible sections are missing")
    if any(parser.visibility_by_id.get(item, True) for item in REQUIRED_VISIBLE_IDS):
        errors.append("accessibility: required content is hidden by itself or an ancestor")
    if any(tag == "button" and attrs.get("type") != "button" for tag, attrs in parser.elements):
        errors.append("accessibility: buttons must use type button")


def _validate_copy_contract(parser: SiteHTML, errors: list[str]) -> None:
    expected = {
        "agent-copy-controls": (
            "div",
            {
                "class": "copy-rail",
                "id": "agent-copy-controls",
                "role": "group",
                "aria-label": "Agent prompt copy controls",
                "hidden": None,
            },
        ),
        "copy-agent-prompt": (
            "button",
            {
                "id": "copy-agent-prompt",
                "type": "button",
                "aria-describedby": "agent-copy-status",
            },
        ),
        "agent-copy-status": (
            "span",
            {
                "class": "copy-status",
                "id": "agent-copy-status",
                "role": "status",
                "aria-live": "polite",
                "aria-atomic": "true",
            },
        ),
    }
    indexed = {
        attrs.get("id"): (tag, attrs)
        for tag, attrs in parser.elements
        if attrs.get("id")
    }
    if any(indexed.get(element_id) != value for element_id, value in expected.items()):
        errors.append("copy control: exact progressive markup required")
    for element_id in ("copy-agent-prompt", "agent-copy-status"):
        if "agent-copy-controls" not in parser.ancestors_by_id.get(element_id, ()):
            errors.append("copy control: interactive elements must remain in hidden group")
    if parser.visibility_by_id.get("agent-copy-controls") is not True:
        errors.append("copy control: enhancement must be hidden before JavaScript")
    prompt = indexed.get("agent-install-prompt")
    if prompt is None or prompt[0] != "code" or prompt[1] != {"id": "agent-install-prompt"}:
        errors.append("copy control: exact visible prompt target required")


def _validate_resources(
    parser: SiteHTML,
    contract: dict[str, object],
    errors: list[str],
) -> None:
    scripts = [attrs for tag, attrs in parser.elements if tag == "script"]
    if scripts != [{"src": "assets/app.js", "defer": None}]:
        errors.append("html: exactly one deferred local script required")
    if parser.inline_script:
        errors.append("html: inline scripts are not allowed")
    styles = [attrs for tag, attrs in parser.elements if tag == "link"]
    if styles != [{"rel": "stylesheet", "href": "assets/styles.css"}]:
        errors.append("html: exactly one local stylesheet required")
    csp_records = [
        (index, attrs, parser.parents[index])
        for index, (tag, attrs) in enumerate(parser.elements)
        if tag == "meta"
        and (attrs.get("http-equiv") or "").lower() == "content-security-policy"
    ]
    expected_csp = {"http-equiv": "Content-Security-Policy", "content": CSP}
    if [attrs for _, attrs, _ in csp_records] != [expected_csp]:
        errors.append("html: exact restrictive content security policy required")
    if len(csp_records) == 1:
        position, _, parent = csp_records[0]
        first_resource = min(
            (
                index
                for index, (tag, _) in enumerate(parser.elements)
                if tag in {"link", "script"}
            ),
            default=len(parser.elements),
        )
        if parent != "head" or position > first_resource:
            errors.append("html: CSP must be a direct head child before resources")
    if any(
        tag == "meta"
        and (attrs.get("http-equiv") or "").lower()
        not in {"", "content-security-policy"}
        for tag, attrs in parser.elements
    ):
        errors.append("html: only the approved CSP http-equiv is allowed")
    approved_aoa = contract.get("aoa_url")
    if not isinstance(approved_aoa, str):
        errors.append("html: approved academy link is unavailable")
        approved_aoa = ""
    approved_template = contract.get("template_url")
    if not isinstance(approved_template, str):
        errors.append("html: approved template link is unavailable")
        approved_template = ""
    approved_repository = contract.get("repository_url")
    if not isinstance(approved_repository, str):
        errors.append("html: approved repository link is unavailable")
        approved_repository = ""
    approved_external = {approved_aoa, approved_repository, approved_template}
    for tag, attrs in parser.elements:
        resource_names = set(attrs) & RESOURCE_ATTRIBUTES
        if resource_names and tag not in {"a", "link", "script"}:
            errors.append("html: resource-bearing attribute is not allowed")
        if tag != "a":
            continue
        target = attrs.get("href")
        if not target:
            errors.append("html: every anchor needs an approved destination")
        elif target.startswith("#"):
            fragment = target[1:]
            if not fragment or parser.ids.count(fragment) != 1:
                errors.append("html: local fragment must resolve to one unique ID")
        elif target not in approved_external:
            errors.append("html: external anchor is not approved")


def _has_disallowed_control(value: str) -> bool:
    return any(
        unicodedata.category(character) == "Cc" and character not in "\n\r\t"
        for character in value
    )
