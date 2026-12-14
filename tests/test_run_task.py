from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run_task  # noqa: E402


class StaticPreflightTests(unittest.TestCase):
    def test_validation_does_not_execute_task_code(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            marker = root / "host_code_was_executed"
            program = root / "program.py"
            program.write_text(
                "from pathlib import Path\n"
                "# EVOLVE-BLOCK-START\n"
                "VALUE = 1\n"
                "# EVOLVE-BLOCK-END\n"
                f"Path({str(marker)!r}).write_text('executed')\n"
                "def evaluate():\n    return {'scores_to_maximize': {'score': 1.0}}\n",
                encoding="utf-8",
            )

            run_task.validate_program(program)

            self.assertFalse(marker.exists(), "static preflight must not execute task code")

    def test_validation_requires_top_level_evaluate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            program = Path(temp_dir) / "program.py"
            program.write_text(
                "# EVOLVE-BLOCK-START\nVALUE = 1\n# EVOLVE-BLOCK-END\ndef helper():\n    return 1\n",
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                run_task.validate_program(program)

    def test_validation_rejects_invalid_syntax(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            program = Path(temp_dir) / "program.py"
            program.write_text(
                "# EVOLVE-BLOCK-START\nVALUE = 1\n# EVOLVE-BLOCK-END\ndef evaluate(\n",
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                run_task.validate_program(program)

    def test_validation_requires_exactly_one_well_formed_evolve_block(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            program = Path(temp_dir) / "program.py"
            program.write_text(
                "def evaluate():\n    return {'scores_to_maximize': {'score': 1.0}}\n",
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                run_task.validate_program(program)

    def test_validation_rejects_empty_evolve_block(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            program = Path(temp_dir) / "program.py"
            program.write_text(
                "# EVOLVE-BLOCK-START\n# nothing to evolve\n# EVOLVE-BLOCK-END\n"
                "def evaluate():\n    return {'scores_to_maximize': {'score': 1.0}}\n",
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                run_task.validate_program(program)


class RequestContextPatchTests(unittest.TestCase):
    def test_request_context_patch_is_applied_only_before_model_send(self) -> None:
        source_text = (
            "import asyncio\n"
            "import traceback\n\n"
            "async def step():\n"
            "  try:\n"
            "      prompt = 'seed prompt'\n"
            "      llm_sample = await llm.generate_async(prompt)\n"
            "      scores, output = await evaluator.run_async(code)\n"
            "  except ValueError:\n"
            "      pass\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "alpha_evolve.py"
            source.write_text(source_text, encoding="utf-8")
            run_task.patch_request_context(source)
            updated = source.read_text(encoding="utf-8")

        compile(updated, "patched-alpha-evolve.py", "exec")
        self.assertEqual(updated.count("llm_sample = await llm.generate_async(prompt)"), 1)
        self.assertIn("studio_request_context.txt", updated)
        self.assertIn("# Additional context", updated)
        self.assertIn("await evaluator.run_async(code)", updated)
        self.assertIn("prompt = prompt + '\\n\\n# Additional context\\n' + request_context", updated)
        self.assertEqual(source_text.count("def step"), updated.count("def step"))

    def test_request_context_patch_fails_closed_for_unrecognized_upstream_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "alpha_evolve.py"
            source.write_text("import traceback\n# upstream changed\n", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "Unsupported upstream prompt-to-model path"):
                run_task.patch_request_context(source)


class BudgetOverrideTests(unittest.TestCase):
    def test_budget_override_changes_only_num_llm_calls(self) -> None:
        original = (
            "name: demo\n\nbudget:\n  num_llm_calls: 40\n  num_coroutines: 3\n\nmodules:\n  llm: GenAILLMClient\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "task.yaml"
            config.write_text(original, encoding="utf-8")

            run_task.patch_budget(config, 12)

            updated = config.read_text(encoding="utf-8")
            self.assertIn("  num_llm_calls: 12\n", updated)
            self.assertIn("  num_coroutines: 3\n", updated)
            self.assertIn("modules:\n  llm: GenAILLMClient\n", updated)
            self.assertNotIn("num_llm_calls: 40", updated)

    def test_budget_override_preserves_comments_line_endings_and_other_sections(self) -> None:
        original = (
            "name: demo\r\n"
            "budget: # per-run limit\r\n"
            "  num_llm_calls: 40 # original value\r\n"
            "  num_coroutines: 3\r\n"
            "modules:\r\n"
            "  num_llm_calls: 999\r\n"
        )
        expected = original.replace("num_llm_calls: 40 # original value", "num_llm_calls: 9 # original value", 1)
        self.assertEqual(run_task.update_budget_text(original, 9), expected)

    def test_budget_override_updates_only_direct_child_and_rejects_ambiguous_targets(self) -> None:
        original = (
            "budget:\n"
            "  limits:\n"
            "    num_llm_calls: 761\n"
            "  num_llm_calls: 40 # keep this comment\n"
            "metadata: {kind: example}\n"
            "  num_llm_calls: 887\n"
        )
        expected = original.replace(
            "  num_llm_calls: 40 # keep this comment",
            "  num_llm_calls: 9 # keep this comment",
            1,
        )
        self.assertEqual(run_task.update_budget_text(original, 9), expected)

        malformed = "budget:\n  num_llm_calls: not-an-integer\n"
        nested_only = "budget:\n  limits:\n    num_llm_calls: 40\n"
        duplicate = "budget:\n  num_llm_calls: 40\n  num_llm_calls: 41\n"
        outside_budget = "budget:\n  num_coroutines: 1\nmetadata: {}\n  num_llm_calls: 887\n"
        for text in (malformed, nested_only, duplicate, outside_budget):
            with self.subTest(text=text), self.assertRaises(ValueError):
                run_task.update_budget_text(text, 9)

    def test_budget_override_requires_expected_yaml_field(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "task.yaml"
            config.write_text("name: demo\nmodules:\n  llm: GenAI\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                run_task.patch_budget(config, 5)

    def test_budget_override_enforces_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "task.yaml"
            config.write_text("budget:\n  num_llm_calls: 40\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                run_task.patch_budget(config, 0)


class DivergenceGuardPatchTests(unittest.TestCase):
    UPSTREAM = (
        "from components import exceptions\n\n\n"
        "class BaseEvaluator:\n"
        "    pass\n\n\n"
        "class DockerEvaluator(BaseEvaluator):\n"
        "    def run(self, code, parent_output=None):\n"
        "        return {'score': 1.0}, None\n"
    )

    def _patch(self, text: str, **overrides) -> str:
        task = Path(self._temp.name) / "task"
        task.mkdir(exist_ok=True)
        source = Path(self._temp.name) / "evaluator_client.py"
        source.write_text(text, encoding="utf-8")
        arguments = {
            "mode": "enforce",
            "task": task,
            "task_name": "demo",
            "report": Path(self._temp.name) / "divergence.jsonl",
            "timeout": 120,
            "memory": "512m",
        }
        arguments.update(overrides)
        run_task.patch_divergence_guard(source, **arguments)
        return source.read_text(encoding="utf-8")

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)

    def test_guard_patch_appends_a_compiling_wrapper(self) -> None:
        updated = self._patch(self.UPSTREAM)

        compile(updated, "patched-evaluator.py", "exec")
        self.assertTrue(updated.startswith(self.UPSTREAM), "the upstream copy must be unchanged")
        self.assertIn("from studio_trusted.divergence import install_guard", updated)
        self.assertIn("_studio_install_guard(DockerEvaluator,", updated)
        self.assertIn("exceptions.CodeExecutionError", updated)
        self.assertIn("'mode': 'enforce'", updated)
        self.assertIn("'taskName': 'demo'", updated)
        self.assertIn("'wallSeconds': 180", updated)
        self.assertIn("'memoryBytes': 536870912", updated)

    def test_guard_patch_caps_the_recomputation_at_the_platform_ceiling(self) -> None:
        updated = self._patch(self.UPSTREAM, timeout=2000)

        self.assertIn("'wallSeconds': 300", updated)

    def test_guard_patch_fails_closed_for_unrecognized_upstream_layout(self) -> None:
        for text in (
            "class DockerEvaluator:\n    pass\n",
            "from components import exceptions\n",
            "from components import exceptions\n\n\nclass OtherEvaluator:\n    pass\n",
        ):
            with self.subTest(text=text), self.assertRaisesRegex(SystemExit, "Unsupported upstream evaluator layout"):
                self._patch(text)

    def test_divergence_report_summary_counts_rejections(self) -> None:
        report = Path(self._temp.name) / "divergence.jsonl"
        self.assertIsNone(run_task.summarise_divergence_report(report))

        report.write_text('{"rejected": false}\n{"rejected": true}\n\n{"rejected": false}\n', encoding="utf-8")
        self.assertEqual(run_task.summarise_divergence_report(report), (3, 1))

        report.write_text('{"rejected": false}\nnot json\n', encoding="utf-8")
        self.assertIsNone(run_task.summarise_divergence_report(report))


class TrustedScoringModeTests(unittest.TestCase):
    def test_a_dry_run_runs_no_candidate_code_unless_trusted_scoring_is_asked_for(self) -> None:
        self.assertEqual(run_task.resolve_trusted_scoring(None, dry_run=True), "off")
        for requested in ("off", "report", "enforce"):
            with self.subTest(requested=requested):
                self.assertEqual(run_task.resolve_trusted_scoring(requested, dry_run=True), requested)

    def test_every_other_run_keeps_enforce_as_the_default(self) -> None:
        self.assertEqual(run_task.resolve_trusted_scoring(None, dry_run=False), "enforce")
        self.assertEqual(run_task.resolve_trusted_scoring("report", dry_run=False), "report")

    def test_the_last_line_of_a_dry_run_is_true_on_every_host(self) -> None:
        nothing_ran = run_task.dry_run_summary(None)
        self.assertIn("no candidate code was run", nothing_ran)
        skipped = run_task.dry_run_summary({"requested": "enforce", "applied": False, "reason": "x"})
        self.assertIn("no candidate code was run", skipped)
        no_sandbox = run_task.dry_run_summary({"applied": True, "evaluation": {"sandbox": None}})
        self.assertIn("could not start a sandbox", no_sandbox)
        self.assertNotIn("ran the seed program", no_sandbox)
        namespaces = run_task.dry_run_summary({"applied": True, "evaluation": {"sandbox": {"backend": "namespaces"}}})
        self.assertIn("ran the seed program in the namespaces sandbox", namespaces)
        self.assertNotIn("no Docker container", namespaces)
        docker = run_task.dry_run_summary({"applied": True, "evaluation": {"sandbox": {"backend": "docker"}}})
        self.assertIn("ran the seed program in a Docker container", docker)
        self.assertNotIn("no Docker container", docker)


class RunAuthorizationTests(unittest.TestCase):
    def test_live_model_run_requires_explicit_authorization_even_with_key(self) -> None:
        with self.assertRaisesRegex(SystemExit, "allow-paid-model-calls"):
            run_task.validate_run_authorization(
                dry_run=False,
                eval_only=False,
                allow_paid_model_calls=False,
                api_key="present-but-not-authorized",
            )

    def test_live_model_run_requires_key_after_explicit_authorization(self) -> None:
        with self.assertRaisesRegex(SystemExit, "GEMINI_API_KEY"):
            run_task.validate_run_authorization(
                dry_run=False,
                eval_only=False,
                allow_paid_model_calls=True,
                api_key=None,
            )

    def test_dry_run_and_eval_only_do_not_need_paid_authorization_or_key(self) -> None:
        for dry_run, eval_only in ((True, False), (False, True)):
            with self.subTest(dry_run=dry_run, eval_only=eval_only):
                self.assertIsNone(
                    run_task.validate_run_authorization(
                        dry_run=dry_run,
                        eval_only=eval_only,
                        allow_paid_model_calls=False,
                        api_key=None,
                    )
                )

    def test_dry_run_and_eval_only_are_mutually_exclusive(self) -> None:
        with self.assertRaisesRegex(SystemExit, "cannot be combined"):
            run_task.validate_run_authorization(
                dry_run=True,
                eval_only=True,
                allow_paid_model_calls=False,
                api_key=None,
            )


if __name__ == "__main__":
    unittest.main()
