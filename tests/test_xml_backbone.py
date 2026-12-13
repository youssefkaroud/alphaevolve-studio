"""XML backbone tests: lossless council documents, data framing, and safe parsing."""

from __future__ import annotations

import unittest

from studio_codec import xml_backbone


def _pack() -> dict:
    return {
        "format": "studio.council-prompt/v1",
        "orchestration": "single-model-five-mindsets",
        "providerCallsMade": False,
        "apiKeyRequired": False,
        "candidateCodeExecuted": False,
        "brief": {
            "goal": "Improve <candidate> & keep evidence",
            "intent": "local_solve",
            "task": {
                "name": "interval_scheduling_qaoa",
                "taskYamlSha256": "a" * 64,
                "candidateSha256": None,
            },
            "rubric": [{"id": "correctness", "criterion": "c", "donePredicate": "p"}],
            "evidencePacket": {
                "readiness.gates": {"executionAllowed": False},
                "candidate_search.eliteFraction": 0.25,
                "count": 3,
                "flag": True,
                "nothing": None,
            },
        },
        "seats": [
            {
                "seat": "conductor",
                "mindset": "Conductor / Architect",
                "brief": "b",
                "readsOtherPositionsInRound1": False,
            }
        ],
        "protocol": ["1. Frame: use the evidencePacket as data."],
        "guardrails": ["Never embed API keys."],
        "principles": [{"id": "P1", "rule": "r"}],
        "outputContract": {"schemaVersion": "studio.council/v1", "requiredTopLevel": ["a", "b"]},
        "markdown": "# heading",
    }


def _transcript() -> dict:
    return {
        "schemaVersion": "studio.council/v1",
        "mode": "offline_deterministic",
        "intent": "local_solve",
        "goal": "g",
        "task": {"name": "demo", "sha256": "b" * 64},
        "positions": [
            {"seat": "conductor", "claims": [{"id": "C1", "statement": "s", "confidence": 0.7}], "confidence": 0.6}
        ],
        "crossReviews": [{"seat": "explorer", "agreements": ["C1"], "disagreements": []}],
        "synthesis": {
            "seat": "arbiter",
            "verdict": "revise",
            "summary": "s",
            "necessary": ["a"],
            "notNecessary": ["b"],
            "consensusScore": 0.5,
            "consensusIsAdvisory": True,
        },
        "safety": {"executionAllowed": False, "candidateCodeExecuted": False},
    }


class XmlBackboneRoundTripTests(unittest.TestCase):
    def test_prompt_pack_round_trips_exactly(self) -> None:
        pack = _pack()
        rendered = xml_backbone.render_council_prompt(pack)
        decoded = xml_backbone.decode_council_prompt(rendered)
        for key in ("brief", "seats", "protocol", "guardrails", "principles", "outputContract"):
            self.assertEqual(decoded[key], pack[key], key)
        self.assertEqual(decoded["format"], pack["format"])
        self.assertEqual(decoded["orchestration"], pack["orchestration"])
        self.assertFalse(decoded["providerCallsMade"])
        self.assertFalse(decoded["apiKeyRequired"])
        self.assertFalse(decoded["candidateCodeExecuted"])

    def test_transcript_round_trips_exactly(self) -> None:
        transcript = _transcript()
        decoded = xml_backbone.decode_council_review(xml_backbone.render_council_transcript(transcript))
        self.assertEqual(decoded, transcript)

    def test_untrusted_text_is_framed_as_data(self) -> None:
        rendered = xml_backbone.render_council_prompt(_pack())
        self.assertIn('role="data" untrusted="true"', rendered)
        goal_line = next(line for line in rendered.splitlines() if 'key="goal"' in line)
        self.assertIn('untrusted="true"', goal_line)
        self.assertIn("&lt;candidate&gt; &amp; keep evidence", rendered)
        self.assertNotIn("<candidate>", rendered)

    def test_number_and_boolean_types_survive(self) -> None:
        decoded = xml_backbone.decode_council_prompt(xml_backbone.render_council_prompt(_pack()))
        evidence = decoded["brief"]["evidencePacket"]
        self.assertIs(evidence["count"], 3)
        self.assertIsInstance(evidence["count"], int)
        self.assertIs(evidence["flag"], True)
        self.assertIsNone(evidence["nothing"])
        self.assertEqual(evidence["candidate_search.eliteFraction"], 0.25)

    def test_brief_evidence_keys_with_dots_are_literal(self) -> None:
        rendered = xml_backbone.render_council_prompt(_pack())
        self.assertIn('key="readiness.gates"', rendered)
        decoded = xml_backbone.decode_council_prompt(rendered)
        self.assertIn("readiness.gates", decoded["brief"]["evidencePacket"])


class XmlBackboneSafetyTests(unittest.TestCase):
    def test_doctype_and_entities_are_rejected(self) -> None:
        payloads = [
            '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]><r>&x;</r>',
            '<r><!ENTITY x "y"></r>',
            "<r>&xxe;</r>",
        ]
        for payload in payloads:
            with self.subTest(payload=payload), self.assertRaises(xml_backbone.XmlBackboneError):
                xml_backbone.parse(payload)

    def test_external_entity_file_read_is_never_attempted(self) -> None:
        try:
            xml_backbone.parse('<!DOCTYPE r [<!ENTITY e SYSTEM "file:///etc/passwd">]><r>&e;</r>')
        except xml_backbone.XmlBackboneError:
            pass
        else:  # pragma: no cover - defensive
            self.fail("DTD-bearing XML must never parse")

    def test_depth_and_size_limits(self) -> None:
        deep = "<a>" * 30 + "x" + "</a>" * 30
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.parse(deep, max_depth=8)
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.parse("<a>" + "x" * 500 + "</a>", max_bytes=64)
        wide = "<r>" + "".join(f"<i>{index}</i>" for index in range(60)) + "</r>"
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.parse(wide, max_elements=10)

    def test_malformed_and_wrong_root(self) -> None:
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.parse("<r><unclosed></r>")
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.decode_council_prompt("<other/>")
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.decode_council_review("<council-prompt/>")

    def test_invalid_utf8_bytes_rejected(self) -> None:
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.parse(b"<r>\xff\xfe</r>")

    def test_control_characters_are_refused_at_render_time(self) -> None:
        pack = _pack()
        pack["brief"]["goal"] = "bad\x01value"
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.render_council_prompt(pack)

    def test_duplicate_keys_are_rejected(self) -> None:
        with self.assertRaises(xml_backbone.XmlBackboneError):
            xml_backbone.decode(
                '<r><section name="brief"><field key="a" type="string">1</field>'
                '<field key="a" type="string">2</field></section></r>'
            )


class XmlBackboneGenericTests(unittest.TestCase):
    def test_generic_document_decode(self) -> None:
        text = (
            '<payload><section name="rows"><item type="object">'
            '<field key="a" type="number">1</field></item></section></payload>'
        )
        self.assertEqual(xml_backbone.decode(text), {"rows": [{"a": 1}]})

    def test_empty_root_decodes_to_empty_string(self) -> None:
        self.assertEqual(xml_backbone.decode("<root/>"), "")


if __name__ == "__main__":
    unittest.main()
