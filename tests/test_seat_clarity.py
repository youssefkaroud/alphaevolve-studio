"""The clarity benchmark is pinned to the documents it measures."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_models import (  # noqa: E402
    clarity,
    evaluate_clarity,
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

    def test_an_answer_without_a_score_is_left_out(self) -> None:
        rows = self._answers(self.CLEAR_MARGINS, self.UNCLEAR_MARGINS)
        rows.append({"label": "unclear", "logits": None})
        points = evaluate_clarity.operating_points(rows)
        self.assertEqual(points[-1]["unclearTotal"], 6)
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
