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

from studio_models import clarity  # noqa: E402
from studio_models import evaluate_clarity  # noqa: E402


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

    def test_prompt_carries_the_passage_and_both_answers(self) -> None:
        item = next(item for item in self.items if item.item_id == "search-vague-quantity")
        prompt = clarity.prompt_for(item)
        self.assertIn("a few variables", prompt)
        self.assertNotIn("≤12 variables", prompt)
        self.assertIn("CLEAR or UNCLEAR", prompt)
        self.assertIn("\n- `solver:", prompt)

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
            "items": 4,
            "accuracy": 0.75,
            "scoredAccuracy": 0.5,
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
        self.assertIn("### example/model (float32)", section)
        self.assertIn("75.0% (3/4)", section)
        self.assertIn("| contradiction | 2/2 |", section)
        self.assertIn("| always-UNCLEAR baseline | 50.0% |", section)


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
        self.assertEqual(report["alwaysUnclearBaseline"], 0.5)
        self.assertIn("### ", evaluate_clarity.render_markdown(report))

    def test_a_tokenizer_without_a_chat_template_still_gets_a_prompt(self) -> None:
        class Plain:
            chat_template = None

        prompt = evaluate_clarity.build_prompt(Plain(), "the passage")
        self.assertTrue(prompt.startswith(clarity.SYSTEM_PROMPT))
        self.assertTrue(prompt.endswith("Answer:"))


if __name__ == "__main__":
    unittest.main()
