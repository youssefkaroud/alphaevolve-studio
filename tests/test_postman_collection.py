"""The Postman collection's size is pinned, and the documents state it.

The collection grew after the last Newman run, and the documents kept the old
figures: one said 20 requests / 68 assertions, three said 21 / 72. The counts
are now computed from the collection file and the documents are held to them.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLLECTION = ROOT / "postman" / "AlphaEvolve-Studio-Local.postman_collection.json"

REQUESTS = 21
TEST_BLOCKS = 52
ASSERTIONS = 108
#: The one dated Newman measurement, which the collection has outgrown.
DATED_ASSERTIONS = 72
DATED_ON = "2026-12-08"
CANONICAL = f"{REQUESTS} requests, {TEST_BLOCKS} test blocks and {ASSERTIONS} assertions"

DOCUMENTS = (
    "README.md",
    "postman/README.md",
    *(str(path.relative_to(ROOT)) for path in sorted((ROOT / "docs").glob("*.md"))),
)
COUNT = re.compile(r"\b(\d+)(?:/(\d+))?[- ](requests?|assertions?)\b")


def _requests(node: dict) -> list[dict]:
    found = []
    for item in node.get("item", []):
        if "request" in item:
            found.append(item)
        else:
            found.extend(_requests(item))
    return found


def _test_scripts(node: dict) -> list[str]:
    scripts = []
    for event in node.get("event", []):
        if event.get("listen") == "test":
            source = event["script"]["exec"]
            scripts.append("\n".join(source) if isinstance(source, list) else source)
    for item in node.get("item", []):
        scripts.extend(_test_scripts(item))
    return scripts


def count_collection() -> dict[str, int]:
    """Count requests, ``pm.test`` blocks and ``pm.expect`` calls in the file."""
    data = json.loads(COLLECTION.read_text(encoding="utf-8"))
    scripts = _test_scripts(data)
    return {
        "requests": len(_requests(data)),
        "testBlocks": sum(len(re.findall(r"\bpm\.test\s*\(", script)) for script in scripts),
        "assertions": sum(len(re.findall(r"\bpm\.expect\s*\(", script)) for script in scripts),
    }


class PostmanCollectionTests(unittest.TestCase):
    def test_collection_size_is_pinned(self) -> None:
        self.assertEqual(
            count_collection(),
            {"requests": REQUESTS, "testBlocks": TEST_BLOCKS, "assertions": ASSERTIONS},
        )

    def test_every_request_is_named_and_has_a_method(self) -> None:
        data = json.loads(COLLECTION.read_text(encoding="utf-8"))
        for item in _requests(data):
            with self.subTest(name=item.get("name")):
                self.assertTrue(item.get("name"))
                self.assertIn(item["request"].get("method"), {"GET", "POST", "PUT", "PATCH", "DELETE"})

    def test_documents_state_the_pinned_size(self) -> None:
        for relative in ("postman/README.md", "docs/local-web-workbench.md", "docs/project-review.md"):
            with self.subTest(document=relative):
                self.assertIn(CANONICAL, (ROOT / relative).read_text(encoding="utf-8"))

    def test_no_document_states_another_size(self) -> None:
        for relative in DOCUMENTS:
            for number, line in enumerate((ROOT / relative).read_text(encoding="utf-8").splitlines(), start=1):
                for match in COUNT.finditer(line):
                    first, second, word = match.groups()
                    where = f"{relative}:{number}: {match.group(0)!r}"
                    if word.startswith("request"):
                        self.assertEqual(first, str(REQUESTS), where)
                        self.assertIn(second, (None, str(REQUESTS)), where)
                        continue
                    if first == str(ASSERTIONS):
                        self.assertIn(second, (None, str(ASSERTIONS)), where)
                        continue
                    self.assertEqual(first, str(DATED_ASSERTIONS), where)
                    self.assertIn(second, (None, str(DATED_ASSERTIONS)), where)
                    self.assertIn(DATED_ON, line, f"{where} is a dated measurement and must say so")


if __name__ == "__main__":
    unittest.main()
