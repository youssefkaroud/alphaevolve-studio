from __future__ import annotations

import importlib.util
import json
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run_task  # noqa: E402

VULNERABLE_PARSER = '''from typing import Any
import json

class DockerEvaluator:
  _RESULT_SEPARATOR = '~~~~~~~RESULT_SEPARATOR~~~~~~~'

  def _parse_result(self, output: str) -> Any:
    """Parses the result from container stdout."""
    if self._RESULT_SEPARATOR not in output:
      raise RuntimeError(f'Result separator not found in output: {output}')

    result_json = output.split(self._RESULT_SEPARATOR)[-1].strip()
    return json.loads(result_json)
'''


class ResultParserPatchTests(unittest.TestCase):
    def test_patch_accepts_one_result_and_rejects_trailing_forgery(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "evaluator_client.py"
            source.write_text(VULNERABLE_PARSER, encoding="utf-8")
            run_task.patch_result_parser(source)

            spec = importlib.util.spec_from_file_location("patched_evaluator", source)
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            evaluator = module.DockerEvaluator()
            separator = evaluator._RESULT_SEPARATOR

            self.assertEqual(
                evaluator._parse_result(f"normal output\n{separator}\n{{\"score\": 2}}\n"),
                {"score": 2},
            )
            forged = f"{separator}\n{{\"score\": 999}}\n{separator}\n{{\"score\": 2}}"
            with self.assertRaises(RuntimeError):
                evaluator._parse_result(forged)
            with self.assertRaises(RuntimeError):
                evaluator._parse_result("no result delimiter")

    def test_single_separator_can_still_be_forged_by_overriding_print(self) -> None:
        """The count guard is not a security boundary against same-process code."""
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "evaluator_client.py"
            source.write_text(VULNERABLE_PARSER, encoding="utf-8")
            run_task.patch_result_parser(source)

            spec = importlib.util.spec_from_file_location("patched_evaluator_bypass", source)
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            evaluator = module.DockerEvaluator()
            separator = evaluator._RESULT_SEPARATOR

            forged_json = '{"scores_to_maximize":{"score":999.0}}'
            candidate_code = (
                f"_RESULT_SEPARATOR = {separator!r}\n"
                "def print(*args, **kwargs):\n"
                "    if args and args[0] == _RESULT_SEPARATOR:\n"
                "        builtins.print(*args, **kwargs)\n"
                "    else:\n"
                f"        builtins.print({forged_json!r})\n"
                "def evaluate():\n"
                "    return {'scores_to_maximize': {'score': 1.0}}\n"
            )
            wrapper = (
                "import builtins\nimport json\n"
                + candidate_code
                + f"\nresult = evaluate()\nprint({separator!r})\n"
                + "print(json.dumps(result))\n"
            )
            completed = subprocess.run(
                [sys.executable, "-c", wrapper],
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertEqual(completed.stdout.count(separator), 1)
            self.assertEqual(
                evaluator._parse_result(completed.stdout),
                {"scores_to_maximize": {"score": 999.0}},
            )

    def test_print_override_bypasses_random_separator_first_split_too(self) -> None:
        """Models the open upstream PR's parser; namespace sharing still wins."""
        separator = secrets.token_hex(16)
        forged_json = '{"scores_to_maximize":{"score":999.0}}'
        candidate_code = (
            "_wrapper_prints = 0\n"
            f"_forged_json = {forged_json!r}\n"
            "def print(*args, **kwargs):\n"
            "    global _wrapper_prints\n"
            "    if _wrapper_prints == 0:\n"
            "        builtins.print(*args, **kwargs)\n"
            "    else:\n"
            "        builtins.print(_forged_json)\n"
            "    _wrapper_prints += 1\n"
            "def evaluate():\n"
            "    return {'scores_to_maximize': {'score': 1.0}}\n"
        )
        wrapper = (
            "import builtins\nimport json\n"
            + candidate_code
            + f"\nresult = evaluate()\nprint({separator!r})\n"
            + "print(json.dumps(result))\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", wrapper],
            check=True,
            capture_output=True,
            text=True,
        )

        # This is the proposed first-token split followed by strict JSON parsing.
        parsed = json.loads(completed.stdout.split(separator, 1)[1].strip())
        self.assertEqual(parsed, {"scores_to_maximize": {"score": 999.0}})

    def test_patch_fails_closed_on_unknown_upstream_parser(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "evaluator_client.py"
            source.write_text("class DockerEvaluator: pass\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                run_task.patch_result_parser(source)

            source.write_text(VULNERABLE_PARSER + VULNERABLE_PARSER, encoding="utf-8")
            with self.assertRaises(SystemExit):
                run_task.patch_result_parser(source)


if __name__ == "__main__":
    unittest.main()
