"""TOON v4.4 codec tests: canonical forms, quoting, strict errors, and limits."""

from __future__ import annotations

import random
import unittest

from studio_codec import toon


class ToonCanonicalFormTests(unittest.TestCase):
    def test_appendix_a_examples_encode_exactly(self) -> None:
        cases = [
            ({"id": 123, "name": "Ada", "active": True}, "id: 123\nname: Ada\nactive: true"),
            ({"user": {"id": 123, "name": "Ada"}}, "user:\n  id: 123\n  name: Ada"),
            ({"tags": ["admin", "ops", "dev"]}, "tags[3]: admin,ops,dev"),
            ({"pairs": [[1, 2], [3, 4]]}, "pairs[2]:\n  - [2]: 1,2\n  - [2]: 3,4"),
            (
                {"items": [{"sku": "A1", "qty": 2, "price": 9.99}, {"sku": "B2", "qty": 1, "price": 14.5}]},
                "items[2]{sku,qty,price}:\n  A1,2,9.99\n  B2,1,14.5",
            ),
            (
                {
                    "orders": [
                        {"id": 1, "customer": {"name": "Ada", "country": "DK"}, "total": 99},
                        {"id": 2, "customer": {"name": "Bob", "country": "UK"}, "total": 149},
                    ]
                },
                "orders[2]{id,customer{name,country},total}:\n  1,Ada,DK,99\n  2,Bob,UK,149",
            ),
            (
                {"users": {"alice": {"age": 30, "city": "Berlin"}, "bob": {"age": 25, "city": "Oslo"}}},
                "users[2:]{age,city}:\n  alice: 30,Berlin\n  bob: 25,Oslo",
            ),
            ({"items": [1, {"a": 1}, "text"]}, "items[3]:\n  - 1\n  - a: 1\n  - text"),
            (
                {"items": [{"id": 1, "name": "First"}, {"id": 2, "name": "Second", "extra": True}]},
                "items[2]:\n  - id: 1\n    name: First\n  - id: 2\n    name: Second\n    extra: true",
            ),
            (
                {"items": [{"users": [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Bob"}], "status": "active"}]},
                "items[1]:\n  - users[2]{id,name}:\n      1,Ada\n      2,Bob\n    status: active",
            ),
            ({"name": ""}, 'name: ""'),
            ({"tags": []}, "tags: []"),
            ({"version": "123"}, 'version: "123"'),
            ({"enabled": "true"}, 'enabled: "true"'),
            (
                {
                    "root": {
                        "level1": {
                            "level2": {
                                "level3": {"items": [{"id": 1, "val": "a"}, {"id": 2, "val": "b"}]}
                            }
                        }
                    }
                },
                "root:\n  level1:\n    level2:\n      level3:\n        items[2]{id,val}:\n          1,a\n          2,b",
            ),
            ({"my-key": [1, 2, 3]}, '"my-key"[3]: 1,2,3'),
            (
                {"x-items": [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Bob"}]},
                '"x-items"[2]{id,name}:\n  1,Ada\n  2,Bob',
            ),
        ]
        for value, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(toon.encode(value), expected)
                self.assertEqual(toon.decode(expected), value)

    def test_root_forms(self) -> None:
        self.assertEqual(toon.encode([1, 2, 3]), "[3]: 1,2,3")
        self.assertEqual(toon.decode("[3]: 1,2,3"), [1, 2, 3])
        self.assertEqual(
            toon.encode({"alice": {"age": 30, "city": "Berlin"}, "bob": {"age": 25, "city": "Oslo"}}),
            "[2:]{age,city}:\n  alice: 30,Berlin\n  bob: 25,Oslo",
        )
        self.assertEqual(toon.encode([]), "[]")
        self.assertEqual(toon.decode(toon.encode([])), [])
        self.assertEqual(toon.encode({}), "")
        self.assertEqual(toon.decode(""), {})
        self.assertEqual(toon.decode("[]"), [])
        self.assertEqual(toon.decode("42"), 42)
        self.assertEqual(toon.decode("hello"), "hello")

    def test_numbers_preserve_lossless_json_typing(self) -> None:
        # Studio deviates from §2's 1.0->1/0.0->0 canonicalization so canonical
        # JSON digests survive a TOON round-trip (float vs int are distinct).
        self.assertEqual(toon.encode({"a": 1.0}), "a: 1.0")
        self.assertEqual(toon.encode({"a": -0.0}), "a: -0.0")
        self.assertEqual(toon.encode({"a": 0.0}), "a: 0.0")
        self.assertEqual(toon.encode({"a": 1}), "a: 1")
        self.assertEqual(toon.encode({"a": 1e-7}), "a: 1e-7")
        self.assertEqual(toon.encode({"a": 1e21}), "a: 1e+21")
        self.assertEqual(toon.encode({"a": 0.3333333333333333}), "a: 0.3333333333333333")
        self.assertEqual(toon.encode({"a": 9007199254740992}), "a: 9007199254740992")
        self.assertEqual(toon.encode({"a": float("nan")}), "a: null")
        for value in (-0.0, 1.0, 1e-7, 1e21, 1.5e-9, 123456789.0, 2.5e20):
            self.assertEqual(toon.decode(toon.encode({"a": value}))["a"], value)

    def test_string_and_key_quoting(self) -> None:
        self.assertEqual(toon.encode({"s": "true"}), 's: "true"')
        self.assertEqual(toon.encode({"s": "null"}), 's: "null"')
        self.assertEqual(toon.encode({"s": "-x"}), 's: "-x"')
        self.assertEqual(toon.encode({"s": "#x"}), 's: "#x"')
        self.assertEqual(toon.encode({"s": " x"}), 's: " x"')
        self.assertEqual(toon.encode({"s": "a,b"}), 's: "a,b"')
        self.assertEqual(toon.encode({"s": "a:b"}), 's: "a:b"')
        self.assertEqual(toon.encode({"s": "line\nbreak"}), 's: "line\\nbreak"')
        self.assertEqual(toon.encode({"s": "tab\there"}), 's: "tab\\there"')
        self.assertEqual(toon.encode({"s": chr(1)}), 's: "\\u0001"')
        self.assertEqual(toon.decode('s: "line\\nbreak"'), {"s": "line\nbreak"})
        self.assertEqual(toon.decode('"my.key": 1'), {"my.key": 1})
        self.assertEqual(toon.decode('"a\\u0001b": 1'), {"a\x01b": 1})

    def test_delimiter_header_is_honored(self) -> None:
        text = "items[2\t]{id\tname}:\n  1\tAda\n  2\tBob"
        self.assertEqual(toon.decode(text), {"items": [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Bob"}]})
        self.assertEqual(toon.decode("tags[3|]: a|b|c"), {"tags": ["a", "b", "c"]})
        self.assertEqual(toon.decode("links[2]{id,url}:\n  1,\"http://a:b\"\n  2,\"x\""), {
            "links": [{"id": 1, "url": "http://a:b"}, {"id": 2, "url": "x"}]
        })

    def test_legacy_empty_forms_and_list_items(self) -> None:
        self.assertEqual(toon.decode("a[0]:"), {"a": []})
        self.assertEqual(toon.decode("[0]:"), [])
        self.assertEqual(toon.decode("a[0|]:"), {"a": []})
        self.assertEqual(toon.decode("items[2]:\n  - []\n  - [0]:"), {"items": [[], []]})
        self.assertEqual(toon.decode("items[1]:\n  - []"), {"items": [[]]})
        self.assertEqual(toon.decode("a: {}"), {"a": "{}"})
        self.assertEqual(toon.decode("root:\n  key: value"), {"root": {"key": "value"}})
        self.assertEqual(toon.decode("a:\nb: 1"), {"a": {}, "b": 1})

    def test_comments_and_blank_lines_outside_spans(self) -> None:
        text = "# header comment\na: 1\n\n# note\nb: 2\n"
        self.assertEqual(toon.decode(text), {"a": 1, "b": 2})

    def test_round_trip_random_json(self) -> None:
        rng = random.Random(20261208)
        alphabets = ["a", "B", "0", " ", ",", ":", '"', "\\", "[", "]", "{", "}", "-", "#", "\n", "é", "🎉"]

        def scalar() -> object:
            choice = rng.randrange(6)
            if choice == 0:
                return None
            if choice == 1:
                return rng.choice([True, False])
            if choice == 2:
                return rng.randrange(-10**6, 10**6)
            if choice == 3:
                return round(rng.uniform(-1e6, 1e6), 6)
            return "".join(rng.choice(alphabets) for _ in range(rng.randrange(0, 6)))

        def build(depth: int) -> object:
            if depth <= 0 or rng.random() < 0.45:
                return scalar()
            if rng.random() < 0.5:
                return {f"k{index}": build(depth - 1) for index in range(rng.randrange(0, 4))}
            return [build(depth - 1) for _ in range(rng.randrange(0, 4))]

        for _ in range(150):
            value = build(4)
            self.assertEqual(toon.decode(toon.encode(value)), value)

    def test_tabular_detection_requires_uniform_primitive_columns(self) -> None:
        mixed = {"rows": [{"a": 1, "b": {"x": 1}}, {"a": 2, "b": None}]}
        self.assertIn("  - a: 1", toon.encode(mixed))
        uniform = {"rows": [{"a": 1, "b": {"x": 1}}, {"a": 2, "b": {"x": 2}}]}
        self.assertEqual(toon.encode(uniform), "rows[2]{a,b{x}}:\n  1,1\n  2,2")
        with_empty = {"rows": [{}, {"a": 1}]}
        self.assertIn("  -", toon.encode(with_empty))


class ToonStrictDecodeTests(unittest.TestCase):
    def assert_rejects(self, text: str, *fragments: str) -> None:
        with self.assertRaises(toon.ToonError) as caught:
            toon.decode(text)
        for fragment in fragments:
            self.assertIn(fragment, str(caught.exception))

    def test_count_and_width_mismatches(self) -> None:
        self.assert_rejects("tags[5]: a,b,c", "declares 5")
        self.assert_rejects("items[3]{id,name}:\n  1,Ada\n  2,Bob", "declares 3")
        self.assert_rejects("items[1]{id,name}:\n  1,Ada\n  2,Bob", "declares 1")
        self.assert_rejects("items[2]{id,name}:\n  1,Ada,extra\n  2,Bob", "row has 3 cells")
        self.assert_rejects("users[2:]{age}:\n  alice: 30\n  bob: 25\n  carol: 40", "declares 2")
        self.assert_rejects("users[2:]{age}:\n  alice: 30\n  alice: 25", "duplicate keyed entry")
        self.assert_rejects("a[2]: 1,2,3", "declares 2")

    def test_syntax_errors(self) -> None:
        self.assert_rejects('name: "bad\\xescape"', "Invalid escape")
        self.assert_rejects('name: "unterminated', "Unterminated")
        self.assert_rejects('name: "x" trailing', "closing quote")
        self.assert_rejects('name: "\\ud800"', "Surrogate")
        self.assert_rejects("user:\n  key value", "key: value")
        self.assert_rejects("items[3]{id,name}", "malformed array header")
        self.assert_rejects("items[1]{id,name}:\n   - value", "multiple of 2")
        self.assert_rejects("a: 1\n a: 2", "multiple of 2")
        self.assert_rejects("a[2]: 1,2\n b: 3", "multiple of 2")
        self.assert_rejects("root:\n    a: 1", "unexpected indentation")
        self.assert_rejects("a[2]{x,y}: 1,2", "Nothing may follow")
        self.assert_rejects("[1]: 1\nextra: 2", "trailing content")
        self.assert_rejects("items[1]:\n  - 1\nstray line", "key: value")
        self.assert_rejects("a: 1\n- b", "expected a 'key: value' entry")
        self.assert_rejects("items[0]:\n  - 1", "empty array")
        self.assert_rejects("a[1]:\n  x", "no list follows")

    def test_duplicate_keys_and_field_names(self) -> None:
        self.assert_rejects("a: 1\na: 2", "duplicate key")
        self.assert_rejects("root:\n  a: 1\n  a: 2", "duplicate key")
        self.assert_rejects("items[1]{a,a}:\n  1,2", "Duplicate field name")
        self.assert_rejects("items[1]{a{x},a{y}}:\n  1,2", "Duplicate field name")
        self.assert_rejects("items[1]{}:\n  1", "empty")

    def test_limits_are_enforced_without_preallocation(self) -> None:
        self.assert_rejects("a[999999999]: 1", "Declared length")
        with self.assertRaises(toon.ToonError):
            toon.decode("a: " + "x" * 400, max_bytes=100)
        with self.assertRaises(toon.ToonError):
            toon.decode("\n".join(f"k{index}: {index}" for index in range(60)), max_lines=10)
        with self.assertRaises(toon.ToonError):
            toon.decode("a:\n  b:\n    c:\n      d: 1", max_depth=2)
        with self.assertRaises(toon.ToonError):
            toon.decode("a[3]: 1,2,3", max_nodes=2)
        self.assertEqual(toon.decode("a[1000000000]: x,y", strict=False), {"a": ["x", "y"]})

    def test_non_strict_never_rejects_count_mismatch(self) -> None:
        self.assertEqual(toon.decode("a[1]: x,y", strict=False), {"a": ["x", "y"]})

    def test_tabs_in_indentation_rejected(self) -> None:
        self.assert_rejects("a:\n\tb: 1", "tabs")

    def test_crlf_and_bom_are_accepted(self) -> None:
        self.assertEqual(toon.decode("\ufeffa: 1\r\nb: 2\r\n"), {"a": 1, "b": 2})

    def test_declared_length_never_truncates_rows(self) -> None:
        with self.assertRaises(toon.ToonError):
            toon.decode("items[1]:\n  - 1\n  - 2")
        self.assertEqual(toon.decode("items[1]:\n  - 1\n  - 2", strict=False), {"items": [1, 2]})


class ToonNonStrictTests(unittest.TestCase):
    def test_non_strict_recovers_counts_only(self) -> None:
        self.assertEqual(toon.decode("tags[5]: a,b,c", strict=False), {"tags": ["a", "b", "c"]})
        self.assertEqual(
            toon.decode("items[3]{id}:\n  1\n  2", strict=False), {"items": [{"id": 1}, {"id": 2}]}
        )
        with self.assertRaises(toon.ToonError):
            toon.decode('name: "bad\\q"', strict=False)


class ToonSafetyTests(unittest.TestCase):
    def test_prototype_like_keys_are_plain_entries(self) -> None:
        decoded = toon.decode("__proto__: 1\nconstructor: 2\ntoString: 3")
        self.assertEqual(decoded, {"__proto__": 1, "constructor": 2, "toString": 3})
        self.assertIsInstance(decoded, dict)

    def test_dotted_keys_are_literal(self) -> None:
        text = 'task.name: demo\n"readiness.gates": closed'
        self.assertEqual(toon.decode(text), {"task.name": "demo", "readiness.gates": "closed"})

    def test_lone_surrogate_cannot_be_encoded(self) -> None:
        with self.assertRaises(toon.ToonError):
            toon.encode({"a": "\ud800"})

    def test_control_characters_preserved(self) -> None:
        value = {"a": "x\x00y\x1f"}
        self.assertEqual(toon.decode(toon.encode(value)), value)


if __name__ == "__main__":
    unittest.main()
