"""Static accessibility checks for the browser workbench's markup and styles.

These run without a browser, so they cannot see a rendered page. They check
what can be checked from the source: names for controls, unique ids, valid
ARIA, heading order, and text colours that are legible on the surface they are
drawn on. The rendered page is scanned with axe-core in CI
(``.github/workflows/accessibility.yml``); this file is the part that fails
locally and in the unit suite.
"""

from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "local_studio" / "web"
INDEX = WEB / "index.html"
STYLES = WEB / "assets" / "studio.css"

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
CONTROLS = {"input", "select", "textarea"}
REFERENCING = ("for", "aria-labelledby", "aria-controls", "aria-describedby", "aria-owns")
LANG = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
ROLES = {
    "alert", "alertdialog", "application", "article", "banner", "button", "cell", "checkbox", "columnheader",
    "combobox", "complementary", "contentinfo", "definition", "dialog", "directory", "document", "feed", "figure",
    "form", "grid", "gridcell", "group", "heading", "img", "link", "list", "listbox", "listitem", "log", "main",
    "marquee", "math", "menu", "menubar", "menuitem", "menuitemcheckbox", "menuitemradio", "navigation", "none",
    "note", "option", "presentation", "progressbar", "radio", "radiogroup", "region", "row", "rowgroup",
    "rowheader", "scrollbar", "search", "searchbox", "separator", "slider", "spinbutton", "status", "switch",
    "tab", "table", "tablist", "tabpanel", "term", "textbox", "timer", "toolbar", "tooltip", "tree", "treegrid",
    "treeitem",
}  # fmt: skip
ARIA_ATTRIBUTES = {
    "aria-activedescendant", "aria-atomic", "aria-autocomplete", "aria-busy", "aria-checked", "aria-colcount",
    "aria-colindex", "aria-colspan", "aria-controls", "aria-current", "aria-describedby", "aria-details",
    "aria-disabled", "aria-errormessage", "aria-expanded", "aria-flowto", "aria-haspopup", "aria-hidden",
    "aria-invalid", "aria-keyshortcuts", "aria-label", "aria-labelledby", "aria-level", "aria-live", "aria-modal",
    "aria-multiline", "aria-multiselectable", "aria-orientation", "aria-owns", "aria-placeholder",
    "aria-posinset", "aria-pressed", "aria-readonly", "aria-relevant", "aria-required", "aria-roledescription",
    "aria-rowcount", "aria-rowindex", "aria-rowspan", "aria-selected", "aria-setsize", "aria-sort",
    "aria-valuemax", "aria-valuemin", "aria-valuenow", "aria-valuetext",
}  # fmt: skip

#: Text colours drawn on the two dark panels, and the lightest part of the
#: surface behind them. Every other text colour must be legible on white or on
#: the background its own rule declares.
DARK_SURFACES = {
    "#f4faf5": "#214c42",  # .submission-row
    "#edf7f2": "#173f38",  # .privacy-card
    "#d0e0d8": "#214c42",  # .evaluation-form label
    "#d2ebdf": "#173f38",  # .privacy-card code
    "#b4ddc8": "#173f38",  # .privacy-foot
    "#c5d8d1": "#173f38",  # .privacy-card p
    "#c2d8ce": "#214c42",  # .submission-copy p
    "#9de0be": "#173f38",  # .privacy-icon
    "#bbd2c8": "#214c42",  # .evaluation-form small
    "#a8d2bc": "#214c42",  # .submission-row .panel-kicker
}
#: WCAG 2.1 AA, 1.4.3: text needs 4.5:1 unless it is large.
MINIMUM_CONTRAST = 4.5


class Element:
    def __init__(self, tag: str, attrs: dict[str, str], parent: Element | None) -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[Element] = []
        self.text: list[str] = []

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def visible_text(self) -> str:
        """Text a screen reader would read, skipping hidden subtrees."""
        if self.attrs.get("aria-hidden") == "true":
            return ""
        parts = list(self.text)
        for child in self.children:
            parts.append(child.visible_text())
        return " ".join(part.strip() for part in parts if part.strip())


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#document", {}, None)
        self.stack = [self.root]

    def _start(self, tag: str, attrs: list[tuple[str, str | None]]) -> Element:
        element = Element(tag, {key: value or "" for key, value in attrs}, self.stack[-1])
        self.stack[-1].children.append(element)
        if tag not in VOID:
            self.stack.append(element)
        return element

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs)

    def handle_endtag(self, tag):
        for depth in range(len(self.stack) - 1, 0, -1):
            if self.stack[depth].tag == tag:
                del self.stack[depth:]
                return

    def handle_data(self, data):
        self.stack[-1].text.append(data)


def _luminance(colour: str) -> float:
    channels = (int(colour[index : index + 2], 16) / 255 for index in (1, 3, 5))
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    """WCAG contrast ratio between two ``#rrggbb`` colours."""
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _rules(css: str) -> list[tuple[str, dict[str, str], str]]:
    """(selector, declarations) for every plain rule, with variables resolved."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    variables = dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})\s*;", css))

    def resolve(value: str) -> str:
        name = re.fullmatch(r"var\((--[\w-]+)\)", value.strip())
        return variables.get(name.group(1), value.strip()) if name else value.strip()

    rules = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        # A rule inside an at-rule is matched with the at-rule's prelude in front
        # of it; the rule's own selector is what follows the last brace.
        prelude, brace, inner = selector.rpartition("{")
        declarations = {}
        for declaration in body.split(";"):
            if ":" in declaration:
                key, _, value = declaration.partition(":")
                declarations[key.strip()] = resolve(value)
        rules.append(((inner if brace else selector).strip(), declarations, prelude.strip()))
    return rules


class MarkupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tree = _Tree()
        cls.tree.feed(INDEX.read_text(encoding="utf-8"))
        cls.elements = [element for element in cls.tree.root.walk() if element.tag != "#document"]
        cls.by_id = {element.attrs["id"]: element for element in cls.elements if element.attrs.get("id")}

    def _named(self, element: Element) -> str:
        labelledby = element.attrs.get("aria-labelledby", "")
        if labelledby:
            return " ".join(self.by_id[i].visible_text() for i in labelledby.split() if i in self.by_id)
        if element.attrs.get("aria-label"):
            return element.attrs["aria-label"]
        if element.tag in CONTROLS:
            label = next(
                (e for e in self.elements if e.tag == "label" and e.attrs.get("for") == element.attrs.get("id")),
                None,
            )
            if label is None:
                ancestor = element.parent
                while ancestor is not None and ancestor.tag != "label":
                    ancestor = ancestor.parent
                label = ancestor
            if label is not None:
                return label.visible_text()
        return element.visible_text() or element.attrs.get("title", "")

    def test_language_title_and_viewport(self) -> None:
        html = next(element for element in self.elements if element.tag == "html")
        self.assertRegex(html.attrs.get("lang", ""), LANG)
        titles = [element for element in self.elements if element.tag == "title"]
        self.assertEqual(len(titles), 1)
        self.assertTrue(titles[0].visible_text())
        viewport = next(e for e in self.elements if e.tag == "meta" and e.attrs.get("name") == "viewport")
        self.assertIn("width=device-width", viewport.attrs.get("content", ""))
        self.assertNotRegex(viewport.attrs.get("content", ""), r"user-scalable\s*=\s*no|maximum-scale\s*=\s*1\b")

    def test_one_main_landmark_and_ordered_headings(self) -> None:
        self.assertEqual(sum(1 for element in self.elements if element.tag == "main"), 1)
        levels = [int(element.tag[1]) for element in self.elements if re.fullmatch(r"h[1-6]", element.tag)]
        self.assertEqual(levels.count(1), 1)
        self.assertEqual(levels[0], 1)
        for previous, current in zip(levels, levels[1:], strict=False):
            with self.subTest(previous=previous, current=current):
                self.assertLessEqual(current, previous + 1)

    def test_ids_are_unique_and_every_reference_resolves(self) -> None:
        ids = [element.attrs["id"] for element in self.elements if element.attrs.get("id")]
        self.assertEqual(len(ids), len(set(ids)))
        for element in self.elements:
            for attribute in REFERENCING:
                for reference in element.attrs.get(attribute, "").split():
                    with self.subTest(element=element.tag, attribute=attribute, reference=reference):
                        self.assertIn(reference, ids)

    def test_every_form_control_has_a_label(self) -> None:
        for element in self.elements:
            if element.tag not in CONTROLS or element.attrs.get("type") == "hidden":
                continue
            with self.subTest(control=element.attrs.get("id") or element.attrs.get("name")):
                self.assertTrue(self._named(element))

    def test_every_button_and_link_has_a_name(self) -> None:
        for element in self.elements:
            if element.tag == "button" or (element.tag == "a" and "href" in element.attrs):
                with self.subTest(element=element.tag, href=element.attrs.get("href")):
                    self.assertTrue(self._named(element))

    def test_aria_and_images_are_valid(self) -> None:
        for element in self.elements:
            with self.subTest(element=element.tag, id=element.attrs.get("id")):
                if element.tag == "img":
                    self.assertIn("alt", element.attrs)
                if "role" in element.attrs:
                    self.assertIn(element.attrs["role"], ROLES)
                for attribute, value in element.attrs.items():
                    if attribute.startswith("aria-"):
                        self.assertIn(attribute, ARIA_ATTRIBUTES)
                        if attribute in ("aria-hidden", "aria-atomic", "aria-busy", "aria-modal"):
                            self.assertIn(value, ("true", "false"))
                tabindex = element.attrs.get("tabindex")
                if tabindex is not None:
                    self.assertLessEqual(int(tabindex), 0)

    def test_labels_point_at_a_control(self) -> None:
        for label in (element for element in self.elements if element.tag == "label"):
            target = label.attrs.get("for")
            with self.subTest(label=label.visible_text(), target=target):
                if target is not None:
                    self.assertIn(target, self.by_id)
                    self.assertIn(self.by_id[target].tag, CONTROLS)
                else:
                    self.assertTrue(any(child.tag in CONTROLS for child in label.walk()))


class StatementTests(unittest.TestCase):
    """The counts in ACCESSIBILITY.md are the counts in the markup."""

    def test_measured_counts_match_the_statement(self) -> None:
        html = INDEX.read_text(encoding="utf-8")
        statement = (ROOT / "ACCESSIBILITY.md").read_text(encoding="utf-8")
        measured = {
            "Live regions": html.count("aria-live=") + html.count('role="status"'),
            "`<label>` elements": html.count("<label"),
            "`aria-label` / `aria-labelledby`": html.count("aria-label=") + html.count("aria-labelledby="),
        }
        for row, expected in measured.items():
            with self.subTest(row=row):
                match = re.search(rf"^\| {re.escape(row)}[^|]*\| (\d+) \|$", statement, flags=re.M)
                self.assertIsNotNone(match, f"{row} is no longer in the statement's table")
                self.assertEqual(int(match.group(1)), expected)


class StylesheetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules = _rules(STYLES.read_text(encoding="utf-8"))

    def test_keyboard_focus_is_visible_and_motion_is_optional(self) -> None:
        focus = [declarations for selector, declarations, _ in self.rules if ":focus-visible" in selector]
        self.assertTrue(focus, "no :focus-visible rule")
        for declarations in focus:
            outline = declarations.get("outline", "")
            self.assertRegex(outline, r"solid\s+(?!rgba)")
            self.assertNotIn("transparent", outline)
        css = STYLES.read_text(encoding="utf-8")
        reduced = re.search(r"@media\s*\([^)]*prefers-reduced-motion:\s*reduce\)[^{]*\{([^}]*)\}", css)
        self.assertIsNotNone(reduced, "no prefers-reduced-motion media query")
        self.assertRegex(reduced.group(1), r"animation[^;]*:\s*(none|[^;]*!important)")

    def test_text_colours_are_legible_on_their_surface(self) -> None:
        checked = 0
        for selector, declarations, _ in self.rules:
            colour = declarations.get("color", "").lower()
            if not re.fullmatch(r"#[0-9a-f]{6}", colour) or ":disabled" in selector:
                continue
            checked += 1
            background = declarations.get("background-color") or declarations.get("background", "")
            surfaces = re.findall(r"#[0-9a-fA-F]{6}", background) or ["#ffffff"]
            if colour in DARK_SURFACES:
                surfaces = [DARK_SURFACES[colour]]
            with self.subTest(selector=selector, colour=colour):
                self.assertGreaterEqual(max(contrast(colour, surface) for surface in surfaces), MINIMUM_CONTRAST)
        self.assertGreater(checked, 40)

    def test_every_dark_surface_entry_is_still_in_the_stylesheet(self) -> None:
        colours = {declarations.get("color", "").lower() for _, declarations, _ in self.rules}
        self.assertLessEqual(set(DARK_SURFACES), colours)


if __name__ == "__main__":
    unittest.main()
