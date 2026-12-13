from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import new_task  # noqa: E402
import studio  # noqa: E402


class CatalogTests(unittest.TestCase):
    def test_catalog_lists_current_tasks_and_templates(self) -> None:
        tasks = studio.discover_assets("task")
        templates = studio.discover_assets("template")
        self.assertEqual(
            {item["slug"] for item in tasks},
            {"interval_scheduling_qaoa", "sonar_fusion", "studio_budget_patch"},
        )
        self.assertEqual(
            {item["slug"] for item in templates},
            {"deep_learning", "python", "sensor_fusion", "scheduling"},
        )
        self.assertIn("schedule_quality", {item["metric"] for item in templates})

    def test_json_catalog_is_machine_readable(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = studio._print_catalog("template", as_json=True)
        self.assertEqual(result, 0)
        catalog = json.loads(output.getvalue())
        self.assertTrue(all(item["kind"] == "template" for item in catalog))

    def test_dashboard_is_offline_first_and_mentions_spend_gate(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = studio._print_dashboard()
        self.assertEqual(result, 0)
        self.assertIn("offline-first", output.getvalue())
        self.assertIn("--allow-paid-model-calls", output.getvalue())
        self.assertIn("defense-in-depth", output.getvalue())


class TaskScaffolderTests(unittest.TestCase):
    def test_templates_are_discovered_and_named_task_is_rendered(self) -> None:
        templates = new_task.available_templates()
        self.assertEqual(set(templates), {"python", "deep-learning", "sensor-fusion", "scheduling"})
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = new_task.create_task("my_scheduling_demo", "scheduling", Path(temp_dir))
            self.assertTrue((destination / "program.py").is_file())
            self.assertIn('name: "my_scheduling_demo"', (destination / "task.yaml").read_text(encoding="utf-8"))
            self.assertEqual(
                (destination / "README.md").read_text(encoding="utf-8").splitlines()[0], "# My Scheduling Demo"
            )

    def test_dry_run_does_not_create_destination_or_parent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "not-created"
            destination = new_task.create_task("preview", "python", output_dir, dry_run=True)
            self.assertEqual(destination, output_dir / "preview")
            self.assertFalse(output_dir.exists())

    def test_scaffolder_refuses_overwrite_and_invalid_names(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            new_task.create_task("existing", "python", Path(temp_dir))
            with self.assertRaises(FileExistsError):
                new_task.create_task("existing", "python", Path(temp_dir))
            with self.assertRaises(ValueError):
                new_task.create_task("../escape", "python", Path(temp_dir))
            with self.assertRaises(ValueError):
                new_task.create_task("unknown", "not-a-template", Path(temp_dir))
            outside = Path(temp_dir) / "outside"
            outside.mkdir()
            symlink = Path(temp_dir) / "linked"
            try:
                symlink.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                return
            with self.assertRaises(FileExistsError):
                new_task.create_task("linked", "python", Path(temp_dir))


class ValidationTests(unittest.TestCase):
    def test_full_catalog_passes_static_validation(self) -> None:
        results = [studio.validate_task_directory(ROOT / asset["path"]) for asset in studio.discover_assets()]
        failures = [(result.path, result.errors) for result in results if not result.ok]
        self.assertEqual(failures, [])

    @unittest.skipIf(studio.yaml is None, "PyYAML is required for YAML schema tests")
    def test_yaml_duplicate_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "task.yaml"
            path.write_text("name: first\nname: second\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate YAML key"):
                studio._load_yaml(path)

    def test_validation_does_not_execute_candidate_code(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            task = Path(temp_dir)
            marker = task / "host-executed"
            (task / "program.py").write_text(
                "from pathlib import Path\n"
                "# EVOLVE-BLOCK-START\nVALUE = 1\n# EVOLVE-BLOCK-END\n"
                f"Path({str(marker)!r}).write_text('bad')\n"
                "def evaluate():\n    return {'scores_to_maximize': {'score': 1.0}}\n",
                encoding="utf-8",
            )
            (task / "task.yaml").write_text(
                'name: "safe_task"\n'
                'problem_spec:\n  program_path: "program.py"\n'
                '  problem_description: "test task"\n  main_metric_name: "score"\n'
                "budget:\n  num_llm_calls: 5\n  num_coroutines: 1\n"
                "modules:\n  database: D\n  prompt_sampler: P\n  llm: L\n  evaluator: E\n  logger: G\n",
                encoding="utf-8",
            )
            result = studio.validate_task_directory(task)
            self.assertTrue(result.ok, result.errors)
            self.assertFalse(marker.exists())


class TerminalSafetyTests(unittest.TestCase):
    def test_doctor_never_prints_api_key_value(self) -> None:
        secret = "test-key-never-display"
        output = io.StringIO()
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": secret}, clear=False):
            with contextlib.redirect_stdout(output):
                result = studio._doctor(None, probe_docker=False)
        self.assertEqual(result, 0)
        self.assertIn("set (value hidden)", output.getvalue())
        self.assertNotIn(secret, output.getvalue())
        self.assertIn("no provider/API request", output.getvalue())

    def test_run_command_requires_repo_or_environment_default(self) -> None:
        output = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(output):
            result = studio._dispatch_run(["tasks/demo", "--dry-run"])
        self.assertEqual(result, 2)
        self.assertIn("ALPHAEVOLVE_REPO", output.getvalue())

    def test_run_delegates_to_secure_wrapper_and_can_use_repo_environment(self) -> None:
        with mock.patch.dict(os.environ, {"ALPHAEVOLVE_REPO": "/opt/alphaevolve"}, clear=True):
            with mock.patch.object(studio.subprocess, "run") as run:
                run.return_value.returncode = 0
                result = studio._dispatch_run(["tasks/demo", "--dry-run"])
        self.assertEqual(result, 0)
        command = run.call_args.args[0]
        self.assertEqual(command[0], "bash")
        self.assertEqual(Path(command[1]).name, "run_secure.sh")
        self.assertEqual(command[-2:], ["--repo", "/opt/alphaevolve"])
        self.assertIn("--dry-run", command)

    def test_request_preview_compacts_only_separate_context_and_preserves_task_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            task = Path(temp_dir) / "task"
            task.mkdir()
            program = task / "program.py"
            config = task / "task.yaml"
            context = Path(temp_dir) / "context.txt"
            program.write_text(
                "# EVOLVE-BLOCK-START\nVALUE = 1\n# EVOLVE-BLOCK-END\n"
                "def evaluate():\n    return {'scores_to_maximize': {'score': 1.0}}\n",
                encoding="utf-8",
            )
            config.write_text(
                'name: "preview_task"\nproblem_spec:\n  problem_description: "Keep results deterministic."\n'
                '  main_metric_name: "score"\n',
                encoding="utf-8",
            )
            context.write_text("Use a fixed seed.\n\nUse a fixed seed.", encoding="utf-8")
            before_program = program.read_bytes()
            before_config = config.read_bytes()
            before_context = context.read_bytes()

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = studio._request_preview(str(task), str(context), as_json=True)

            self.assertEqual(result, 0)
            preview = json.loads(output.getvalue())
            self.assertEqual(preview["compactedContext"], "Use a fixed seed.")
            self.assertTrue(preview["protectedFieldsUnchanged"])
            self.assertEqual(program.read_bytes(), before_program)
            self.assertEqual(config.read_bytes(), before_config)
            self.assertEqual(context.read_bytes(), before_context)

    def test_report_hides_log_content_unless_tail_is_requested(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            task = Path(temp_dir)
            log = task / "runs" / "latest_run.log"
            log.parent.mkdir()
            log.write_text("sensitive diagnostic line\nlast line\n", encoding="utf-8")

            default_output = io.StringIO()
            with contextlib.redirect_stdout(default_output):
                self.assertEqual(studio._report(str(task), tail=0), 0)
            self.assertNotIn("sensitive diagnostic line", default_output.getvalue())

            tail_output = io.StringIO()
            with contextlib.redirect_stdout(tail_output):
                self.assertEqual(studio._report(str(task), tail=1), 0)
            self.assertIn("WARNING: run logs may contain sensitive data", tail_output.getvalue())
            self.assertIn("last line", tail_output.getvalue())
            self.assertNotIn("sensitive diagnostic line", tail_output.getvalue())


class SolveOutputTests(unittest.TestCase):
    """The readable solve report once crashed on names that do not exist."""

    TASK = str(ROOT / "tasks" / "interval_scheduling_qaoa")

    def test_the_readable_report_names_the_problem_method_and_backend(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(studio._solve_task(self.TASK, as_json=False), 0)
        report = output.getvalue()
        headings = (
            "Problem: ",
            "Method: ",
            "Backend: ",
            "Objective: ",
            "Best assignment: ",
            "Most frequent samples: ",
        )
        for heading in headings:
            with self.subTest(heading=heading):
                self.assertIn(heading, report)
        self.assertRegex(report, r"Most frequent samples: [01]{8} × \d+")

    def test_the_readable_report_says_when_the_answer_is_not_proven_best(self) -> None:
        variables = [f"x{index:02d}" for index in range(20)]
        linear = ", ".join(f"{name}: {index + 1}" for index, name in enumerate(variables))
        with tempfile.TemporaryDirectory() as temp_dir:
            task = Path(temp_dir)
            (task / "task.yaml").write_text(
                "name: large_fixture\n"
                "studio_search:\n  solver:\n    method: genetic\n    seed: 1\n"
                "    population_size: 16\n    generations: 8\n"
                f"    problem:\n      name: twenty_variable_fixture\n      variables: [{', '.join(variables)}]\n"
                f"      linear: {{{linear}}}\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(studio._solve_task(str(task), as_json=False), 0)
        report = output.getvalue()
        self.assertIn("No exact reference", report)
        self.assertIn("not proven best", report)
        self.assertNotIn("Exact classical reference", report)
        lines = report.splitlines()
        objective = float(next(line for line in lines if line.startswith("Objective: ")).split(": ")[1])
        assignment = next(line for line in lines if line.startswith("Best assignment: ")).split(": ")[1]
        self.assertEqual(objective, sum(index + 1 for index, bit in enumerate(assignment) if bit == "1"))

    def test_the_json_report_carries_the_same_fields(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(studio._solve_task(self.TASK, as_json=True), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["problem"], "interval_scheduling_8_jobs")
        self.assertIn(result["method"], ("qaoa", "hybrid", "genetic"))
        self.assertTrue(result["method_label"])
        self.assertTrue(result["backend"])
        self.assertFalse(result["candidate_code_executed"])


if __name__ == "__main__":
    unittest.main()
