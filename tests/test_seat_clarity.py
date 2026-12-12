"""The clarity benchmark is pinned to the documents it measures."""

from __future__ import annotations

import http.server
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_models import (  # noqa: E402
    clarity,
    evaluate_clarity,
    llama,
)


class ClarityBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.items = clarity.build_items(ROOT)

    def test_items_are_balanced_and_unique(self) -> None:
        labels = [item.label for item in self.items]
        self.assertEqual(labels.count(clarity.LABEL_CLEAR), labels.count(clarity.LABEL_UNCLEAR))
        self.assertGreaterEqual(len(self.items), 40)
        self.assertEqual(len({item.item_id for item in self.items}), len(self.items))
        self.assertEqual(len({item.text for item in self.items}), len(self.items))

    def test_every_defect_kind_is_represented(self) -> None:
        defects = {item.defect for item in self.items if item.label == clarity.LABEL_UNCLEAR}
        self.assertEqual(defects, set(clarity.DEFECTS))

    def test_each_unclear_item_is_its_passage_with_one_replacement(self) -> None:
        clear = {item.source_id: item.text for item in self.items if item.label == clarity.LABEL_CLEAR}
        mutations = {mutation.mutation_id: mutation for mutation in clarity.MUTATIONS}
        for item in self.items:
            if item.label != clarity.LABEL_UNCLEAR:
                continue
            mutation = mutations[item.item_id]
            self.assertEqual(item.source_id, mutation.source_id)
            self.assertEqual(item.defect, mutation.defect)
            self.assertEqual(clear[item.source_id].replace(mutation.find, mutation.replace), item.text)

    def test_clear_items_are_the_documents_as_written(self) -> None:
        documents = {
            path: clarity.normalise((ROOT / path).read_text(encoding="utf-8"))
            for path in {passage.path for passage in clarity.PASSAGES}
        }
        for passage in clarity.PASSAGES:
            self.assertIn(clarity.normalise(passage.text), documents[passage.path], passage.source_id)

    def test_a_passage_that_is_not_clear_alone_is_shown_self_contained(self) -> None:
        passages = {passage.source_id: passage for passage in clarity.PASSAGES}
        clear = {item.source_id: item for item in self.items if item.label == clarity.LABEL_CLEAR}
        tests = passages["tests"]
        self.assertIsNotNone(tests.standalone)
        self.assertEqual(clear["tests"].text, clarity.normalise(str(tests.standalone)))
        self.assertNotIn("above", clear["tests"].text)
        # The excerpt stays pinned to the document it was taken from.
        self.assertIn(clarity.normalise(tests.text), clarity.normalise((ROOT / tests.path).read_text("utf-8")))
        # A passage that is clear alone is shown as written.
        self.assertIsNone(passages["independent"].standalone)
        self.assertEqual(clear["independent"].text, clarity.normalise(passages["independent"].text))

    def test_only_the_passages_that_are_clear_as_written_have_no_rendering(self) -> None:
        without = {passage.source_id for passage in clarity.PASSAGES if passage.standalone is None}
        self.assertEqual(without, {"independent", "contributing", "terminal-offline"})

    def test_a_drifted_document_is_refused(self) -> None:
        passages = (clarity.Passage("only", "README.md", "a sentence that the README does not contain"),)
        saved = clarity.PASSAGES
        clarity.PASSAGES = passages
        try:
            with self.assertRaisesRegex(ValueError, "no longer present"):
                clarity.build_items(ROOT)
        finally:
            clarity.PASSAGES = saved

    def test_a_drifted_mutation_is_refused(self) -> None:
        mutation = clarity.Mutation("bad", "intro", "contradiction", "text that is not in the passage", "x")
        saved = clarity.MUTATIONS
        clarity.MUTATIONS = (mutation,)
        try:
            with self.assertRaisesRegex(ValueError, "exactly once"):
                clarity.build_items(ROOT)
        finally:
            clarity.MUTATIONS = saved

    def test_an_unclear_item_carries_the_text_the_mutation_introduced(self) -> None:
        mutations = {mutation.mutation_id: mutation for mutation in clarity.MUTATIONS}
        for item in self.items:
            with self.subTest(item=item.item_id):
                if item.label == clarity.LABEL_CLEAR:
                    self.assertIsNone(item.span)
                    continue
                self.assertEqual(item.span, mutations[item.item_id].replace)
                self.assertIn(item.span, item.text)

    def test_prompt_carries_the_passage_and_both_answers(self) -> None:
        item = next(item for item in self.items if item.item_id == "search-vague-quantity")
        prompt = clarity.prompt_for(item)
        self.assertIn("a few variables", prompt)
        self.assertNotIn("≤12 variables", prompt)
        self.assertIn("CLEAR or UNCLEAR", prompt)
        self.assertIn("\n- `solver:", prompt)

    def test_each_protocol_builds_its_own_prompt(self) -> None:
        item = self.items[0]
        direct = clarity.messages_for(item)
        self.assertEqual([message["role"] for message in direct], ["system", "user"])
        self.assertEqual(direct[0]["content"], clarity.SYSTEM_PROMPT)
        self.assertEqual(direct[1]["content"], clarity.prompt_for(item))

        examples = len(clarity.FEWSHOT_EXAMPLES)
        fewshot = clarity.messages_for(item, "fewshot")
        self.assertEqual(len(fewshot), 2 + 2 * examples)
        self.assertEqual([message["role"] for message in fewshot[1:-1]], ["user", "assistant"] * examples)
        self.assertEqual(fewshot[-1]["content"], direct[1]["content"])
        self.assertEqual(sum(message["content"] == "CLEAR" for message in fewshot), examples // 2)
        self.assertEqual(sum(message["content"] == "UNCLEAR" for message in fewshot), examples // 2)

        quote = clarity.messages_for(item, "quote")
        self.assertIn(clarity.present(item.text), quote[-1]["content"])
        self.assertIn("write exactly: NONE", quote[-1]["content"])
        self.assertEqual(clarity.prompt_for(item, "quote"), quote[-1]["content"])
        self.assertEqual(quote[0]["content"], clarity.QUOTE_SYSTEM_PROMPT)
        self.assertNotIn("one word", quote[0]["content"])

        explain = clarity.messages_for(item, "explain")
        self.assertEqual(explain[0]["content"], clarity.EXPLAIN_SYSTEM_PROMPT)
        self.assertIn(clarity.present(item.text), explain[-1]["content"])
        self.assertIn("Answer with one sentence or NONE.", explain[-1]["content"])
        self.assertEqual(clarity.prompt_for(item, "explain"), explain[-1]["content"])
        self.assertNotIn("one word", explain[0]["content"])

    def test_the_worked_examples_are_not_benchmark_items(self) -> None:
        items = {clarity.normalise(item.text) for item in self.items}
        passages = {clarity.normalise(passage.text) for passage in clarity.PASSAGES}
        for passage, label in clarity.FEWSHOT_EXAMPLES:
            with self.subTest(passage=passage):
                self.assertIn(label, (clarity.LABEL_CLEAR, clarity.LABEL_UNCLEAR))
                self.assertNotIn(clarity.normalise(passage), items | passages)

    def test_present_keeps_plain_paragraphs_on_one_line(self) -> None:
        self.assertEqual(clarity.present("one - two - three"), "one - two - three")
        self.assertEqual(clarity.present("**Head** - First - Second"), "**Head**\n- First\n- Second")


class AnswerParsingTests(unittest.TestCase):
    def test_answers_parse_to_a_label(self) -> None:
        cases = {
            "UNCLEAR": "unclear",
            "Unclear.": "unclear",
            "It is unclear": "unclear",
            "**UNCLEAR**": "unclear",
            "CLEAR": "clear",
            "Clear": "clear",
            "The passage is clear, not unclear": "clear",
            "I am not sure": "other",
            "": "other",
        }
        for answer, expected in cases.items():
            with self.subTest(answer=answer):
                self.assertEqual(evaluate_clarity.parse_answer(answer), expected)

    def test_markdown_section_reports_every_measure(self) -> None:
        report = {
            "model": "example/model",
            "dtype": "float32",
            "protocol": "direct",
            "items": 4,
            "accuracy": 0.75,
            "scoredAccuracy": 0.5,
            "calibratedAccuracy": 0.75,
            "clearAccuracy": 0.5,
            "unclearRecall": 1.0,
            "alwaysUnclearBaseline": 0.5,
            "unparsed": 1,
            "byDefect": {"contradiction": {"correct": 2, "total": 2}},
            "seconds": 8.0,
            "answers": [
                {"label": "clear"},
                {"label": "clear"},
                {"label": "unclear"},
                {"label": "unclear"},
            ],
        }
        section = evaluate_clarity.render_markdown(report)
        self.assertIn("### example/model (float32, direct protocol)", section)
        self.assertIn("75.0% (3/4)", section)
        self.assertIn("| contradiction | 2/2 |", section)
        self.assertIn("| always-UNCLEAR baseline | 50.0% |", section)
        self.assertNotIn("not applicable", section)

    def test_the_wrong_answers_are_listed_with_what_the_model_said(self) -> None:
        report = {
            "model": "example/model",
            "dtype": "bfloat16",
            "protocol": "quote",
            "items": 3,
            "accuracy": 1 / 3,
            "scoredAccuracy": None,
            "calibratedAccuracy": None,
            "clearAccuracy": 0.0,
            "unclearRecall": 0.5,
            "alwaysUnclearBaseline": 0.5,
            "localized": 0.0,
            "truncated": 0,
            "unparsed": 0,
            "byDefect": {"contradiction": {"correct": 0, "total": 1}},
            "seconds": 3.0,
            "answers": [
                {"itemId": "intro:clear", "label": "clear", "answer": "Studio | solves\nparts", "correct": False},
                {"itemId": "intro-contradiction", "label": "unclear", "answer": "NONE", "correct": False},
                {"itemId": "install:clear", "label": "clear", "answer": "NONE", "correct": True},
            ],
        }
        section = evaluate_clarity.render_markdown(report)
        self.assertIn("| item judged wrongly | benchmark label | the model's answer |", section)
        self.assertIn("| `intro:clear` | clear | Studio \\| solves parts |", section)
        self.assertIn("| `intro-contradiction` | unclear | NONE |", section)
        self.assertNotIn("`install:clear`", section)

    def test_a_model_that_is_never_wrong_is_said_so(self) -> None:
        report = {
            "model": "example/model",
            "dtype": "float32",
            "protocol": "direct",
            "items": 1,
            "accuracy": 1.0,
            "scoredAccuracy": 1.0,
            "calibratedAccuracy": 1.0,
            "clearAccuracy": 1.0,
            "unclearRecall": 0.0,
            "alwaysUnclearBaseline": 0.0,
            "unparsed": 0,
            "byDefect": {},
            "seconds": 1.0,
            "answers": [{"itemId": "intro:clear", "label": "clear", "answer": "CLEAR", "correct": True}],
        }
        self.assertIn("Every item was judged as the benchmark labels it.", evaluate_clarity.render_markdown(report))

    def test_a_measure_that_does_not_apply_is_said_so(self) -> None:
        report = {
            "model": "example/model",
            "dtype": "float32",
            "protocol": "quote",
            "items": 2,
            "accuracy": 0.5,
            "scoredAccuracy": None,
            "calibratedAccuracy": None,
            "clearAccuracy": 1.0,
            "unclearRecall": 0.0,
            "alwaysUnclearBaseline": 0.5,
            "localized": 0.0,
            "truncated": 0,
            "unparsed": 0,
            "byDefect": {},
            "seconds": 1.0,
            "answers": [{"label": "clear"}, {"label": "unclear"}],
        }
        section = evaluate_clarity.render_markdown(report)
        self.assertIn("| accuracy, first-token score | not applicable |", section)
        self.assertIn("| unclear passages whose sentence was quoted | 0.0% (0/1) |", section)

    def test_quotes_parse_to_a_label(self) -> None:
        cases = {
            "NONE": "clear",
            "none.": "clear",
            "**NONE**": "clear",
            "": "other",
            "   ": "other",
            "The service stores no data on disk.": "unclear",
            "Install the package, then apply the settings listed in the table below.": "unclear",
        }
        for answer, expected in cases.items():
            with self.subTest(answer=answer):
                self.assertEqual(evaluate_clarity.parse_quote(answer), expected)

    def test_a_reasoning_trace_is_stripped_before_parsing(self) -> None:
        self.assertEqual(evaluate_clarity.after_thinking("<think>long thought</think>\n\nUNCLEAR"), "UNCLEAR")
        self.assertEqual(evaluate_clarity.after_thinking("CLEAR"), "CLEAR")
        self.assertEqual(evaluate_clarity.after_thinking("<|im_start|>CLEAR<|im_end|>"), "CLEAR")
        self.assertEqual(evaluate_clarity.after_thinking("<think>still thinking"), "")

    def test_localization_compares_the_quote_with_the_mutation(self) -> None:
        span = "See the attached review for verified evidence and open gaps."
        self.assertTrue(evaluate_clarity.localized(span, span))
        self.assertTrue(evaluate_clarity.localized("see the attached review for verified evidence", span))
        self.assertFalse(evaluate_clarity.localized("See the attached review", span))
        self.assertFalse(evaluate_clarity.localized("The passage is fine.", span))
        self.assertFalse(evaluate_clarity.localized(span, None))


class OperatingPointTests(unittest.TestCase):
    CLEAR_MARGINS = (-4.0, -3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0)
    UNCLEAR_MARGINS = (-1.0, 0.0, 1.0, 2.0, 3.0, 4.0)

    @staticmethod
    def _answers(clear_margins: tuple[float, ...], unclear_margins: tuple[float, ...]) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = [{"label": "clear", "logits": [0.0, margin]} for margin in clear_margins]
        rows += [{"label": "unclear", "logits": [0.0, margin]} for margin in unclear_margins]
        return rows

    def test_a_wider_margin_flags_fewer_clear_passages_and_catches_fewer_defects(self) -> None:
        points = evaluate_clarity.operating_points(self._answers(self.CLEAR_MARGINS, self.UNCLEAR_MARGINS))
        self.assertEqual([point["allowedShare"] for point in points], [0.0, 0.1, 0.2, 0.3])
        self.assertEqual([point["margin"] for point in points], [3.0, 3.0, 2.0, 1.0])
        self.assertEqual(
            [(point["flaggedClear"], point["caughtUnclear"]) for point in points],
            [(0, 1), (0, 1), (1, 2), (2, 3)],
        )
        for point in points:
            self.assertLessEqual(point["flaggedClear"], int(point["allowedShare"] * point["clearTotal"]))
            self.assertEqual((point["clearTotal"], point["unclearTotal"]), (8, 6))

    def test_a_tie_at_the_margin_never_exceeds_the_allowed_share(self) -> None:
        points = evaluate_clarity.operating_points(self._answers((1.0, 1.0, 1.0, 1.0), (0.0, 2.0)))
        self.assertEqual([(point["flaggedClear"], point["caughtUnclear"]) for point in points], [(0, 1)] * 4)

    def test_an_answer_without_a_score_is_never_flagged_or_caught(self) -> None:
        rows = self._answers(self.CLEAR_MARGINS, self.UNCLEAR_MARGINS)
        rows.append({"label": "unclear", "logits": None})
        rows.append({"label": "clear", "logits": None})
        points = evaluate_clarity.operating_points(rows)
        # The margins, and so the points, come from the scored items; the
        # shares are over every item, because an unscored item is never flagged
        # and never caught.
        self.assertEqual([point["margin"] for point in points], [3.0, 3.0, 2.0, 1.0])
        self.assertEqual(
            [(point["flaggedClear"], point["caughtUnclear"]) for point in points],
            [(0, 1), (0, 1), (1, 2), (2, 3)],
        )
        for point in points:
            self.assertEqual((point["clearTotal"], point["unclearTotal"], point["unscored"]), (9, 7, 2))
        self.assertEqual(evaluate_clarity.operating_points([{"label": "clear", "logits": [0.0, 1.0]}]), [])

    def test_the_markdown_section_shows_the_operating_points(self) -> None:
        answers = self._answers(self.CLEAR_MARGINS, self.UNCLEAR_MARGINS)
        report = {
            "model": "example/model",
            "dtype": "bfloat16",
            "protocol": "direct",
            "items": len(answers),
            "accuracy": 0.5,
            "scoredAccuracy": 0.5,
            "calibratedAccuracy": 0.5,
            "clearAccuracy": 0.5,
            "unclearRecall": 0.5,
            "alwaysUnclearBaseline": 0.5,
            "unparsed": 0,
            "byDefect": {},
            "seconds": 1.0,
            "answers": answers,
            "operatingPoints": evaluate_clarity.operating_points(answers),
        }
        section = evaluate_clarity.render_markdown(report)
        self.assertIn("| clear passages flagged | margin required | defects caught |", section)
        self.assertIn("| 0/8 (0.0%) | +3.00 | 1/6 (16.7%) |", section)
        self.assertIn("| 2/8 (25.0%) | +1.00 | 3/6 (50.0%) |", section)
        self.assertNotIn("had no first-token score", section)
        # The measures table is complete before the operating points begin.
        self.assertLess(
            section.index("| seconds per item |"),
            section.index("When the model must prefer UNCLEAR by a wider margin"),
        )

    def test_the_markdown_section_counts_every_item_and_names_the_unscored_ones(self) -> None:
        answers = self._answers(self.CLEAR_MARGINS, self.UNCLEAR_MARGINS)
        for index, row in enumerate(answers):
            row["scoredCorrect"] = index < 7
            row["calibratedCorrect"] = index < 7
        answers.append({"label": "unclear", "logits": None, "scoredCorrect": None, "calibratedCorrect": None})
        report = {
            "model": "example/model",
            "dtype": "bfloat16",
            "protocol": "direct",
            "items": len(answers),
            "accuracy": 0.5,
            "scoredAccuracy": 0.5,
            "calibratedAccuracy": 0.5,
            "clearAccuracy": 0.5,
            "unclearRecall": 0.5,
            "alwaysUnclearBaseline": 0.5,
            "unparsed": 0,
            "byDefect": {},
            "seconds": 1.0,
            "answers": answers,
            "operatingPoints": evaluate_clarity.operating_points(answers),
        }
        section = evaluate_clarity.render_markdown(report)
        # The two scores are over the 14 scored items, not over the 15 items.
        self.assertIn("| accuracy, first-token score | 50.0% (7/14) |", section)
        self.assertIn("| accuracy, bias-calibrated score | 50.0% (7/14) |", section)
        # The operating points are over all 8 clear and all 7 unclear items.
        self.assertIn("| 0/8 (0.0%) | +3.00 | 1/7 (14.3%) |", section)
        self.assertIn("| 2/8 (25.0%) | +1.00 | 3/7 (42.9%) |", section)
        self.assertIn("1 of the 15 items had no first-token score for either word", section)
        self.assertLess(section.index("had no first-token score"), section.index("| defect | caught |"))


def _reply(
    content: str,
    *,
    top: list[tuple[str, float]] | None = None,
    finish_reason: str = "stop",
    prompt_tokens: int = 123,
    reasoning: str | None = None,
) -> dict[str, object]:
    """One answer in the shape a llama.cpp server returns."""
    message: dict[str, object] = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    choice: dict[str, object] = {"index": 0, "message": message, "finish_reason": finish_reason}
    if top is not None:
        choice["logprobs"] = {
            "content": [
                {
                    "token": content[:1] or " ",
                    "logprob": -0.05,
                    "bytes": [],
                    "top_logprobs": [{"token": token, "logprob": score, "bytes": []} for token, score in top],
                }
            ]
        }
    return {"choices": [choice], "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 1}}


class _StubServer:
    """A llama.cpp chat endpoint that answers with canned replies."""

    def __init__(self, replies: list[dict[str, object]] | dict[str, object], status: int = 200) -> None:
        self.requests: list[dict[str, object]] = []
        self.replies = replies
        self.status = status
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _handler(self) -> type[http.server.BaseHTTPRequestHandler]:
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - the name the standard library asks for
                length = int(self.headers.get("Content-Length", "0"))
                stub.requests.append(json.loads(self.rfile.read(length).decode("utf-8")))
                reply = stub.replies
                if isinstance(reply, list):
                    reply = reply[min(len(stub.requests) - 1, len(reply) - 1)]
                body = json.dumps(reply).encode("utf-8")
                self.send_response(stub.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                return

        return Handler

    @property
    def endpoint(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1/chat/completions"

    def __enter__(self) -> _StubServer:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class LlamaClientTests(unittest.TestCase):
    def test_the_two_words_are_scored_from_the_first_token(self) -> None:
        body = _reply("UNCLEAR", top=[("CLEAR", -2.0), ("UNCLEAR", -0.5), ("The", -3.0)])
        self.assertEqual(llama.first_token_scores(body), (-2.0, -0.5))

    def test_a_word_split_across_tokens_is_scored_by_its_first_piece(self) -> None:
        body = _reply("UNCLEAR", top=[("UN", -0.7), ("C", -1.9), ("The", -3.0)])
        self.assertEqual(llama.first_token_scores(body), (-1.9, -0.7))
        self.assertEqual(llama.first_token_scores(_reply("CLEAR", top=[("UNC", -2.5), ("CLE", -0.2)])), (-0.2, -2.5))
        self.assertEqual(llama.first_token_scores(_reply("UNCLEAR", top=[("U", -0.9), ("C", -1.5)])), (-1.5, -0.9))

    def test_markup_and_spaces_around_a_token_are_ignored(self) -> None:
        body = _reply("**UNCLEAR**", top=[("**UNCLEAR**", -0.4), (" clear", -1.4)])
        self.assertEqual(llama.first_token_scores(body), (-1.4, -0.4))

    def test_a_word_that_is_not_among_the_likely_tokens_has_no_score(self) -> None:
        self.assertIsNone(llama.first_token_scores(_reply("CLEAR", top=[("CLEAR", -0.2), ("The", -3.0)])))
        self.assertIsNone(llama.first_token_scores(_reply("CLEAR")))
        self.assertIsNone(llama.first_token_scores({"choices": []}))
        self.assertIsNone(llama.first_token_scores({"choices": [{"logprobs": {"content": []}}]}))
        self.assertIsNone(llama.first_token_scores({"choices": [{"logprobs": {"content": [{}]}}]}))

    def test_a_malformed_candidate_is_skipped(self) -> None:
        body = {
            "choices": [
                {
                    "logprobs": {
                        "content": [
                            {
                                "top_logprobs": [
                                    "not an object",
                                    {"token": "CLEAR"},
                                    {"token": "CLEAR", "logprob": "high"},
                                    {"token": "UNCLEAR", "logprob": -1.0},
                                    {"token": "C", "logprob": -0.5},
                                ]
                            }
                        ]
                    }
                }
            ]
        }
        self.assertEqual(llama.first_token_scores(body), (-0.5, -1.0))

    def test_the_request_carries_the_conversation_and_its_settings(self) -> None:
        with _StubServer(_reply("CLEAR", top=[("CLEAR", -0.1), ("UNCLEAR", -3.0)])) as stub:
            client = llama.LlamaClient(stub.endpoint, "example/model")
            result = client.answer([{"role": "user", "content": "Is it clear?"}], max_tokens=8, logprobs=True)
        (request,) = stub.requests
        self.assertEqual(request["model"], "example/model")
        self.assertEqual(request["messages"], [{"role": "user", "content": "Is it clear?"}])
        self.assertEqual(request["max_tokens"], 8)
        self.assertEqual(request["temperature"], 0)
        self.assertIs(request["cache_prompt"], False)
        self.assertEqual(request["chat_template_kwargs"], {"enable_thinking": False})
        self.assertIs(request["logprobs"], True)
        self.assertEqual(request["top_logprobs"], llama.DEFAULT_TOP_LOGPROBS)
        self.assertEqual(result["answer"], "CLEAR")
        self.assertEqual(result["logits"], (-0.1, -3.0))
        self.assertIs(result["truncated"], False)
        self.assertEqual(result["promptTokens"], 123)

    def test_thinking_and_the_prompt_cache_are_asked_for_only_when_wanted(self) -> None:
        with _StubServer(_reply("UNCLEAR")) as stub:
            client = llama.LlamaClient(stub.endpoint, "example/model", cache_prompt=True)
            result = client.answer([{"role": "user", "content": "?"}], max_tokens=4, thinking=True)
        (request,) = stub.requests
        self.assertEqual(request["chat_template_kwargs"], {"enable_thinking": True})
        self.assertIs(request["cache_prompt"], True)
        self.assertNotIn("logprobs", request)
        self.assertIsNone(result["logits"])

    def test_an_answer_cut_off_at_the_limit_is_counted_as_such(self) -> None:
        with _StubServer(_reply("The passage states", finish_reason="length")) as stub:
            result = llama.LlamaClient(stub.endpoint).answer([{"role": "user", "content": "?"}], max_tokens=4)
        self.assertIs(result["truncated"], True)

    def test_an_error_answer_is_reported_with_its_detail(self) -> None:
        with _StubServer({"error": {"message": "the context is too small"}}, status=400) as stub:
            with self.assertRaisesRegex(llama.LlamaError, r"answered 400: .*context is too small"):
                llama.LlamaClient(stub.endpoint).answer([{"role": "user", "content": "?"}], max_tokens=4)

    def test_an_unreachable_server_is_reported(self) -> None:
        with _StubServer(_reply("CLEAR")) as stub:
            endpoint = stub.endpoint
        with self.assertRaisesRegex(llama.LlamaError, "could not be reached"):
            llama.LlamaClient(endpoint, timeout=5).answer([{"role": "user", "content": "?"}], max_tokens=4)

    def test_an_answer_that_is_not_json_or_has_no_choices_is_refused(self) -> None:
        with _StubServer({"choices": []}) as stub:
            with self.assertRaisesRegex(llama.LlamaError, "no choices"):
                llama.LlamaClient(stub.endpoint).answer([{"role": "user", "content": "?"}], max_tokens=4)
        with _StubServer({"choices": [{"message": {"content": "CLEAR"}}]}) as stub:
            result = llama.LlamaClient(stub.endpoint).answer([{"role": "user", "content": "?"}], max_tokens=4)
        self.assertEqual(result["answer"], "CLEAR")
        self.assertEqual(result["promptTokens"], 0)


class LlamaEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.items = clarity.build_items(ROOT)
        cls.sample = cls.items[:2] + cls.items[-2:]

    def test_the_benchmark_runs_against_the_server(self) -> None:
        clear = _reply("CLEAR", top=[("CLEAR", -0.1), ("UNCLEAR", -3.0)])
        unclear = _reply("UNCLEAR", top=[("CLEAR", -3.0), ("UNCLEAR", -0.1)])
        with _StubServer(
            [_reply("CLEAR", top=[("CLEAR", -0.2), ("UNCLEAR", -2.2)]), clear, clear, unclear, unclear]
        ) as stub:
            report = evaluate_clarity.evaluate("stub/model", self.sample, backend="llama", endpoint=stub.endpoint)
        self.assertEqual(report["backend"], "llama")
        self.assertEqual(report["dtype"], evaluate_clarity.DEFAULT_QUANT)
        self.assertEqual(report["items"], 4)
        self.assertEqual(report["accuracy"], 1.0)
        self.assertEqual(report["scoredAccuracy"], 1.0)
        self.assertEqual(len(stub.requests), 5)
        # The first request is the content-free passage, with one token.
        self.assertEqual(stub.requests[0]["max_tokens"], 1)
        self.assertIn(evaluate_clarity.NULL_PASSAGE, stub.requests[0]["messages"][-1]["content"])
        self.assertTrue(all(request["max_tokens"] == 8 for request in stub.requests[1:]))
        for row in report["answers"]:
            self.assertIsNotNone(row["logits"])
        for point in report["operatingPoints"]:
            self.assertEqual((point["flaggedClear"], point["caughtUnclear"]), (0, 2))
        self.assertIn("### stub/model (Q4_K_M, direct protocol)", evaluate_clarity.render_markdown(report))

    def test_a_sentence_protocol_asks_for_no_scores(self) -> None:
        with _StubServer(
            [_reply("NONE"), _reply("NONE"), _reply("They do not import program.py."), _reply("NONE")]
        ) as stub:
            report = evaluate_clarity.evaluate(
                "stub/model", self.sample, protocol="quote", backend="llama", endpoint=stub.endpoint
            )
        self.assertEqual(len(stub.requests), 4)
        self.assertTrue(all("logprobs" not in request for request in stub.requests))
        self.assertTrue(all(request["max_tokens"] == evaluate_clarity.QUOTE_TOKENS for request in stub.requests))
        self.assertIsNone(report["scoredAccuracy"])
        self.assertEqual([row["parsed"] for row in report["answers"]], ["clear", "clear", "unclear", "clear"])
        self.assertIsNone(report["answers"][2]["scored"])
        self.assertIn("| unclear passages whose sentence was quoted |", evaluate_clarity.render_markdown(report))

    def test_the_think_protocol_takes_the_answer_after_the_trace(self) -> None:
        replies = [
            _reply("<think>the two statements disagree</think>\nUNCLEAR"),
            _reply("<think>nothing wrong</think>CLEAR"),
            _reply("UNCLEAR", reasoning="the two statements disagree"),
            _reply("<think>still thinking", finish_reason="length"),
        ]
        with _StubServer(replies) as stub:
            report = evaluate_clarity.evaluate(
                "stub/model", self.sample, protocol="think", backend="llama", endpoint=stub.endpoint
            )
        self.assertEqual([row["parsed"] for row in report["answers"]], ["unclear", "clear", "unclear", "other"])
        self.assertTrue(all(request["chat_template_kwargs"] == {"enable_thinking": True} for request in stub.requests))
        self.assertTrue(all(request["max_tokens"] == evaluate_clarity.THINK_TOKENS for request in stub.requests))
        self.assertEqual(report["truncated"], 1)

    def test_an_unknown_backend_is_refused_before_anything_is_loaded(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown backend"):
            evaluate_clarity.evaluate("example/model", [], backend="guess")


class EvaluatorArgumentTests(unittest.TestCase):
    def test_an_unknown_protocol_is_refused_before_a_model_is_loaded(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown protocol"):
            evaluate_clarity.evaluate("example/model", [], protocol="guess")


def _has_model_stack() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in ("torch", "transformers", "tokenizers"))


@unittest.skipUnless(_has_model_stack(), "needs torch, transformers and tokenizers (requirements-seats.txt)")
class EvaluationLoopTests(unittest.TestCase):
    """The measurement loop itself, against a tiny randomly initialised model.

    The model knows nothing, so no accuracy is asserted. What is asserted is
    that a real model and tokenizer go through prompt building, generation,
    first-token scoring and the report without a network connection.
    """

    CHAT_TEMPLATE = (
        "{% for m in messages %}<|im_start|>{{ m['role'] }}\n{{ m['content'] }}<|im_end|>\n"
        "{% endfor %}{% if add_generation_prompt %}<|im_start|>assistant\n{% endif %}"
    )

    def _tiny_model(self, directory: Path) -> None:
        from tokenizers import Tokenizer, models, pre_tokenizers
        from transformers import PreTrainedTokenizerFast, Qwen3Config, Qwen3ForCausalLM

        vocab = {
            "<unk>": 0,
            "<pad>": 1,
            "<eos>": 2,
            "<|im_start|>": 3,
            "<|im_end|>": 4,
            "CLEAR": 5,
            "UNCLEAR": 6,
            "assistant": 7,
            "system": 8,
            "user": 9,
        }
        tokenizer = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
        tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
        fast = PreTrainedTokenizerFast(
            tokenizer_object=tokenizer, unk_token="<unk>", pad_token="<pad>", eos_token="<eos>"
        )
        fast.chat_template = self.CHAT_TEMPLATE
        config = Qwen3Config(
            vocab_size=len(vocab),
            hidden_size=32,
            intermediate_size=64,
            num_hidden_layers=2,
            num_attention_heads=4,
            num_key_value_heads=2,
            head_dim=8,
            max_position_embeddings=1024,
            tie_word_embeddings=True,
            eos_token_id=2,
            pad_token_id=1,
        )
        Qwen3ForCausalLM(config).save_pretrained(directory)
        fast.save_pretrained(directory)

    def test_every_item_gets_an_answer_and_a_score(self) -> None:
        items = clarity.build_items(ROOT)
        sample = items[:2] + items[-2:]
        with tempfile.TemporaryDirectory() as temp:
            self._tiny_model(Path(temp))
            report = evaluate_clarity.evaluate(temp, sample, max_new_tokens=3)

        self.assertEqual(report["items"], 4)
        self.assertEqual(len(report["answers"]), 4)
        self.assertEqual({row["label"] for row in report["answers"]}, {clarity.LABEL_CLEAR, clarity.LABEL_UNCLEAR})
        for row in report["answers"]:
            self.assertIn(row["parsed"], (clarity.LABEL_CLEAR, clarity.LABEL_UNCLEAR, "other"))
            self.assertIn(row["scored"], (clarity.LABEL_CLEAR, clarity.LABEL_UNCLEAR))
            self.assertGreater(row["promptTokens"], 100)
            # The operating points are worked out from the report's own rows.
            self.assertIsNotNone(row["logits"])
        self.assertEqual(report["alwaysUnclearBaseline"], 0.5)
        self.assertEqual(len(report["operatingPoints"]), len(evaluate_clarity.FALSE_ALARM_TARGETS))
        for point in report["operatingPoints"]:
            self.assertEqual((point["clearTotal"], point["unclearTotal"]), (2, 2))
            self.assertLessEqual(point["flaggedClear"], int(point["allowedShare"] * 2))
        self.assertIn("### ", evaluate_clarity.render_markdown(report))

    def test_a_tokenizer_without_a_chat_template_still_gets_a_prompt(self) -> None:
        class Plain:
            chat_template = None

        item = clarity.build_items(ROOT)[0]
        prompt = evaluate_clarity.build_prompt(Plain(), clarity.messages_for(item), "direct")
        self.assertTrue(prompt.startswith(f"SYSTEM: {clarity.SYSTEM_PROMPT}"))
        self.assertIn(clarity.present(item.text), prompt)
        self.assertTrue(prompt.endswith("ASSISTANT:"))

    def test_the_quote_protocol_runs_on_a_real_model(self) -> None:
        items = clarity.build_items(ROOT)
        sample = items[:2] + items[-2:]
        with tempfile.TemporaryDirectory() as temp:
            self._tiny_model(Path(temp))
            report = evaluate_clarity.evaluate(temp, sample, protocol="quote", max_new_tokens=3)

        self.assertEqual(report["protocol"], "quote")
        self.assertIsNone(report["scoredAccuracy"])
        self.assertIsNone(report["calibratedAccuracy"])
        self.assertIsNotNone(report["localized"])
        for item, row in zip(sample, report["answers"], strict=True):
            with self.subTest(item=item.item_id):
                self.assertIn(row["parsed"], (clarity.LABEL_CLEAR, clarity.LABEL_UNCLEAR, "other"))
                self.assertIsNone(row["scored"])
                self.assertEqual(row["localized"], evaluate_clarity.localized(row["answer"], item.span))

    def test_the_explain_protocol_runs_on_a_real_model(self) -> None:
        items = clarity.build_items(ROOT)
        sample = items[:2] + items[-2:]
        with tempfile.TemporaryDirectory() as temp:
            self._tiny_model(Path(temp))
            report = evaluate_clarity.evaluate(temp, sample, protocol="explain", max_new_tokens=3)

        self.assertEqual(report["protocol"], "explain")
        self.assertIsNone(report["scoredAccuracy"])
        self.assertIsNotNone(report["localized"])
        for row in report["answers"]:
            with self.subTest(item=row["itemId"]):
                self.assertIn(row["parsed"], (clarity.LABEL_CLEAR, clarity.LABEL_UNCLEAR, "other"))
                self.assertIsNone(row["scored"])
        self.assertIn("whose explanation names the text", evaluate_clarity.render_markdown(report))

    def test_the_think_protocol_runs_on_a_real_model(self) -> None:
        sample = clarity.build_items(ROOT)[:2]
        saved = evaluate_clarity.THINK_TOKENS
        evaluate_clarity.THINK_TOKENS = 4
        try:
            with tempfile.TemporaryDirectory() as temp:
                self._tiny_model(Path(temp))
                report = evaluate_clarity.evaluate(temp, sample, protocol="think", max_new_tokens=2)
        finally:
            evaluate_clarity.THINK_TOKENS = saved

        self.assertEqual(report["protocol"], "think")
        self.assertEqual(len(report["answers"]), 2)
        self.assertLessEqual(report["truncated"], 2)
        self.assertIn("answers cut off at the token limit", evaluate_clarity.render_markdown(report))


if __name__ == "__main__":
    unittest.main()
