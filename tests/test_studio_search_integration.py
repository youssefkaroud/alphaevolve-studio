from __future__ import annotations

import ast
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run_task  # noqa: E402
import studio  # noqa: E402
from studio_search.config import CandidateSearchConfig, parse_studio_search  # noqa: E402
from studio_search.genetic_population import GeneticPopulationDatabase  # noqa: E402
from studio_search.qubo import (  # noqa: E402
    MAX_QAOA_QUBITS,
    QUBOProblem,
    exact_solve,
    solve_genetic,
    solve_hybrid,
    solve_qaoa,
)


@dataclass(frozen=True)
class FakeProgram:
    text: str
    scores: dict[str, float | None]
    output: object | None = None
    sampled_from: str | None = None
    island_index: int | None = None


class TaskSearchConfigTests(unittest.TestCase):
    def test_schedule_task_selects_genetic_candidates_and_local_qaoa(self) -> None:
        config = studio._load_yaml(ROOT / "tasks" / "interval_scheduling_qaoa" / "task.yaml")
        search = parse_studio_search(config)
        self.assertIsNotNone(search)
        assert search is not None
        self.assertEqual(search.candidate_search.method, "genetic")
        self.assertEqual(search.candidate_search.population_size, 32)
        self.assertEqual(search.solver.method, "qaoa")
        self.assertEqual(len(search.solver.problem.variables), 8)
        self.assertEqual(search.solver.seed, 23)

    def test_search_config_rejects_invalid_or_ambiguous_settings(self) -> None:
        cases = [
            {"studio_search": {"candidate_search": {"method": "quantum"}}},
            {"studio_search": {"solver": {"method": "qaoa", "problem": {"variables": []}}}},
            {"studio_search": {"candidate_search": {"method": "genetic", "population_size": 4, "tournament_size": 5}}},
            {
                "studio_search": {
                    "solver": {
                        "method": "qaoa",
                        "problem": {"variables": [str(i) for i in range(MAX_QAOA_QUBITS + 1)]},
                    }
                }
            },
            {"studio_search": {"solver": {"method": "qaoa", "problem": {"variables": ["x"], "extra": 1}}}},
        ]
        for config in cases:
            with self.subTest(config=config), self.assertRaises(ValueError):
                parse_studio_search(config)

    def test_qaoa_and_genetic_solver_results_are_seed_reproducible(self) -> None:
        config = studio._load_yaml(ROOT / "tasks" / "interval_scheduling_qaoa" / "task.yaml")
        search = parse_studio_search(config)
        assert search is not None and search.solver is not None
        problem = search.solver.problem

        qaoa_a = solve_qaoa(problem, seed=23, shots=128, grid_size=4)
        qaoa_b = solve_qaoa(problem, seed=23, shots=128, grid_size=4)
        self.assertEqual(qaoa_a, qaoa_b)
        self.assertEqual(qaoa_a.method, "qaoa-statevector-p1")
        self.assertEqual(qaoa_a.exact_objective, 23.0)
        self.assertEqual(qaoa_a.objective, problem.score(qaoa_a.bitstring))
        self.assertEqual(sum(count for _bits, count in qaoa_a.sample_counts), 128)

        genetic_a = solve_genetic(problem, seed=41, population_size=32, generations=50)
        genetic_b = solve_genetic(problem, seed=41, population_size=32, generations=50)
        self.assertEqual(genetic_a, genetic_b)
        self.assertLessEqual(genetic_a.objective, genetic_a.exact_objective)
        self.assertGreater(genetic_a.evaluations, 0)
        self.assertLessEqual(genetic_a.evaluations, 32 * 50)

    def test_hybrid_solver_returns_the_best_genetic_or_qaoa_candidate(self) -> None:
        config = studio._load_yaml(ROOT / "tasks" / "interval_scheduling_qaoa" / "task.yaml")
        search = parse_studio_search(config)
        assert search is not None and search.solver is not None
        result = solve_hybrid(
            search.solver.problem,
            seed=5,
            shots=64,
            grid_size=4,
            population_size=16,
            generations=12,
        )
        self.assertEqual(result.method, "hybrid-genetic+qaoa")
        self.assertEqual(result.exact_objective, 23.0)
        self.assertEqual(result.objective, search.solver.problem.score(result.bitstring))
        self.assertGreater(result.evaluations, 16 + 64)
        self.assertLessEqual(result.evaluations, (16 * 12) + 16 + 64)
        self.assertTrue(result.qaoa_parameters)

    def test_qubo_parser_rejects_unsafe_and_ambiguous_coefficients(self) -> None:
        malformed = [
            {"variables": ["x"], "linear": {"x": True}},
            {"variables": ["x"], "linear": {"x": float("nan")}},
            {"variables": ["x", "y"], "quadratic": [["x", "y", -1], ["y", "x", -2]]},
            {"variables": ["x"], "quadratic": [["x", "missing", -1]]},
            {"variables": ["x"], "quadratic": [{"left": "x", "right": "x", "weight": -1}]},
            {"variables": ["x"], "quadratic": [{"left": "x", "right": "x", "weight": 0, "typo": 1}]},
        ]
        for data in malformed:
            with self.subTest(data=data), self.assertRaises(ValueError):
                QUBOProblem.from_mapping(data)

    def test_exact_classical_reference_is_independent_and_matches_schedule(self) -> None:
        config = studio._load_yaml(ROOT / "tasks" / "interval_scheduling_qaoa" / "task.yaml")
        search = parse_studio_search(config)
        assert search is not None and search.solver is not None
        optimum, assignments, count = exact_solve(search.solver.problem)
        self.assertEqual(optimum, 23.0)
        self.assertEqual(assignments, ("01010101",))
        self.assertEqual(count, 256)

    def test_qubo_coefficients_match_the_protected_interval_fixture_without_execution(self) -> None:
        task = ROOT / "tasks" / "interval_scheduling_qaoa"
        tree = ast.parse((task / "program.py").read_text(encoding="utf-8"))
        jobs_assignment = next(
            node
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "_JOBS" for target in node.targets)
        )
        jobs = ast.literal_eval(jobs_assignment.value)
        config = studio._load_yaml(task / "task.yaml")
        search = parse_studio_search(config)
        assert search is not None and search.solver is not None
        problem = search.solver.problem

        self.assertEqual(len(jobs), len(problem.variables))
        self.assertEqual(tuple(float(job[2]) for job in jobs), problem.linear)
        expected_conflicts = {
            (left, right)
            for left, (start_a, end_a, _value_a) in enumerate(jobs)
            for right, (start_b, end_b, _value_b) in enumerate(jobs)
            if left < right and start_a < end_b and start_b < end_a
        }
        actual_penalties = {(left, right): weight for left, right, weight in problem.quadratic}
        self.assertEqual(set(actual_penalties), expected_conflicts)
        self.assertTrue(all(weight == -10.0 for weight in actual_penalties.values()))

    def test_solve_command_reports_classical_simulation_and_no_candidate_execution(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = studio._solve_task("tasks/interval_scheduling_qaoa", as_json=True)
        self.assertEqual(result, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["method"], "qaoa")
        self.assertEqual(payload["backend"], "local statevector simulator (classical CPU)")
        self.assertFalse(payload["quantum_hardware_used"])
        self.assertFalse(payload["candidate_code_executed"])
        self.assertFalse(payload["provider_calls_made"])
        self.assertEqual(payload["solution"]["exact_objective"], 23.0)

    def test_solve_command_dispatches_to_task_selected_genetic_method(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            task = Path(temp_dir)
            (task / "task.yaml").write_text(
                "name: genetic_fixture\n"
                "studio_search:\n  solver:\n    method: genetic\n    seed: 4\n"
                "    population_size: 16\n    generations: 8\n"
                "    problem:\n      name: two_variable_fixture\n"
                "      variables: [x, y]\n      linear: {x: 1, y: 2}\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = studio._solve_task(str(task), as_json=True)
        self.assertEqual(result, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["method"], "genetic")
        self.assertEqual(payload["backend"], "classical genetic algorithm")
        self.assertFalse(payload["candidate_code_executed"])
        self.assertGreater(payload["solution"]["evaluations"], 0)
        self.assertLessEqual(payload["solution"]["evaluations"], 16 * 8)

    def test_solver_requires_explicit_task_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            task = Path(temp_dir)
            (task / "task.yaml").write_text("name: no_solver\n", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stderr(output):
                result = studio._solve_task(str(task), as_json=False)
            self.assertEqual(result, 2)
            self.assertIn("no studio_search.solver", output.getvalue())

    def test_studio_validation_rejects_malformed_search_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            task = Path(temp_dir)
            (task / "README.md").write_text("# fixture\n", encoding="utf-8")
            (task / "program.py").write_text(
                "# EVOLVE-BLOCK-START\nVALUE = 1\n# EVOLVE-BLOCK-END\n"
                "def evaluate():\n    return {'scores_to_maximize': {'score': 1.0}}\n",
                encoding="utf-8",
            )
            (task / "task.yaml").write_text(
                "name: invalid_search\n"
                "problem_spec:\n  program_path: program.py\n  problem_description: test\n  main_metric_name: score\n"
                "budget:\n  num_llm_calls: 4\n  num_coroutines: 1\n"
                "modules:\n  database: GreedyDatabase\n  prompt_sampler: P\n  llm: L\n  evaluator: E\n  logger: G\n"
                "studio_search:\n  solver:\n    method: qaoa\n    problem:\n      variables: []\n",
                encoding="utf-8",
            )
            result = studio.validate_task_directory(task)
        self.assertFalse(result.ok)
        self.assertTrue(any("QUBO must define" in error for error in result.errors))


class GeneticCandidatePopulationTests(unittest.TestCase):
    def test_tournament_parent_selection_and_elitist_replacement(self) -> None:
        initial = [FakeProgram("seed", {"quality": 0.2, "validity": 1.0})]
        pool = GeneticPopulationDatabase(
            initial,
            "quality",
            population_size=4,
            tournament_size=2,
            elite_count=1,
            seed=7,
        )
        for index, score in enumerate((0.9, 0.8, 0.7, 0.6, 0.1), start=1):
            pool.register_program(FakeProgram(f"candidate-{index}", {"quality": score, "validity": 1.0}))
        self.assertEqual(pool.get_best_program().text, "candidate-1")
        state = pool.get_state()
        self.assertEqual(len(state["population"]), 4)
        self.assertIn("candidate-1", {program.text for program in state["population"]})

        sample_a = pool.sample_programs(k=4)
        replay = GeneticPopulationDatabase(
            initial,
            "quality",
            population_size=4,
            tournament_size=2,
            elite_count=1,
            seed=7,
        )
        for index, score in enumerate((0.9, 0.8, 0.7, 0.6, 0.1), start=1):
            replay.register_program(FakeProgram(f"candidate-{index}", {"quality": score, "validity": 1.0}))
        sample_b = replay.sample_programs(k=4)
        self.assertEqual([program.text for program in sample_a], [program.text for program in sample_b])
        self.assertEqual(len({program.text for program in sample_a}), 4)
        self.assertTrue(all(program.sampled_from == "genetic_population" for program in sample_a))

    def test_genetic_population_rejects_missing_main_metric(self) -> None:
        with self.assertRaisesRegex(ValueError, "no finite score"):
            GeneticPopulationDatabase([FakeProgram("invalid", {"other": 1.0})], "quality")

    def test_population_state_round_trip_restores_selection_stream(self) -> None:
        initial = [FakeProgram("one", {"quality": 0.1}), FakeProgram("two", {"quality": 0.9})]
        first = GeneticPopulationDatabase(initial, "quality", seed=19)
        restored = GeneticPopulationDatabase(initial, "quality", seed=19)
        restored.set_state(first.get_state())
        self.assertEqual(
            [item.text for item in first.sample_programs(2)],
            [item.text for item in restored.sample_programs(2)],
        )

    def test_genetic_database_patch_targets_only_temporary_upstream_source(self) -> None:
        source_text = "\n".join(
            [
                "from components import configuration",
                "from components import evolution_database",
                "from components import prompting",
                "",
                "_DATABASES = {",
                "    configuration.DatabaseType.GREEDY: evolution_database.GreedyDatabase,",
                "    configuration.DatabaseType.GREEDY_AND_ISLANDS: (",
                "        evolution_database.GreedyAndIslandsDatabase",
                "    ),",
                "}",
                "",
                "def step_loop(prompt_sampler, problem_description, root_individual, previous_individuals):",
                "    prompt = prompt_sampler.sample_prompt(",
                "        problem_description,",
                "        root_individual,",
                "        previous_individuals,",
                "    )",
                "    return prompt",
                "",
            ]
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            components = root / "components"
            components.mkdir()
            source = root / "alpha_evolve.py"
            source.write_text(source_text, encoding="utf-8")
            before = source.read_bytes()
            run_task.patch_genetic_candidate_search(
                source,
                components,
                CandidateSearchConfig(
                    method="genetic",
                    population_size=24,
                    tournament_size=3,
                    elite_count=2,
                    seed=9,
                ),
            )
            updated = source.read_text(encoding="utf-8")
            compile(updated, str(source), "exec")
            shim = (components / "studio_genetic_database.py").read_text(encoding="utf-8")
            compile(shim, str(components / "studio_genetic_database.py"), "exec")
            self.assertNotEqual(source.read_bytes(), before)
            self.assertIn("studio_genetic_database.GeneticPopulationDatabase", updated)
            self.assertIn("Studio genetic candidate search is enabled", updated)
            self.assertIn("population_size=24", shim)
            self.assertTrue((components / "studio_genetic_population.py").is_file())

    def test_genetic_patch_fails_closed_if_upstream_registry_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            components = root / "components"
            components.mkdir()
            source = root / "alpha_evolve.py"
            source.write_text("from components import prompting\n_DATABASES = {}\n", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "Unsupported upstream database registry"):
                run_task.patch_genetic_candidate_search(
                    source,
                    components,
                    CandidateSearchConfig(method="genetic"),
                )


class GeneticRunnerDryRunTests(unittest.TestCase):
    def test_task_selected_genetic_adapter_is_built_only_in_temporary_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task = root / "task"
            repo = root / "upstream"
            shutil.copytree(ROOT / "tasks" / "interval_scheduling_qaoa", task)
            src = repo / "src"
            components = src / "components"
            components.mkdir(parents=True)
            (src / "run.py").write_text("# upstream entry point fixture\n", encoding="utf-8")
            (components / "llm_client.py").write_text(
                "from typing import Sequence\n"
                "model_weights: Sequence[tuple[str, float]] = (\n"
                "    ('gemini-1.5-flash', 1.0),\n"
                "),\n"
                "def make_client(api_key):\n"
                "    return genai.Client(api_key=api_key)\n",
                encoding="utf-8",
            )
            (src / "alpha_evolve.py").write_text(
                "\n".join(
                    [
                        "from components import configuration",
                        "from components import evolution_database",
                        "from components import evaluator_client",
                        "from components import prompting",
                        "_DATABASES = {",
                        "    configuration.DatabaseType.GREEDY: evolution_database.GreedyDatabase,",
                        "    configuration.DatabaseType.GREEDY_AND_ISLANDS: (",
                        "        evolution_database.GreedyAndIslandsDatabase",
                        "    ),",
                        "}",
                        "_EVALUATORS = {}",
                        "def run(config):",
                        "    return _EVALUATORS[config.modules.evaluator]()",
                        "def step_loop(prompt_sampler, problem_description, root_individual, previous_individuals):",
                        "    prompt = prompt_sampler.sample_prompt(",
                        "        problem_description,",
                        "        root_individual,",
                        "        previous_individuals,",
                        "    )",
                        "    return prompt",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (components / "evaluator_client.py").write_text(
                "import json\n"
                "from components import exceptions\n"
                "class BaseEvaluator:\n"
                "  pass\n"
                "class DockerEvaluator(BaseEvaluator):\n"
                "  _RESULT_SEPARATOR = '---'\n"
                "  def _parse_result(self, output: str) -> Any:\n"
                '    """Parses the result from container stdout."""\n'
                "    if self._RESULT_SEPARATOR not in output:\n"
                "      raise RuntimeError(f'Result separator not found in output: {output}')\n"
                "\n"
                "    result_json = output.split(self._RESULT_SEPARATOR)[-1].strip()\n"
                "    return json.loads(result_json)\n",
                encoding="utf-8",
            )
            before_program = (task / "program.py").read_bytes()
            output = io.StringIO()
            argv = [str(ROOT / "run_task.py"), str(task), "--repo", str(repo), "--dry-run"]
            with (
                mock.patch.object(run_task, "_run_trusted_scoring") as trusted,
                mock.patch.object(sys, "argv", argv),
                contextlib.redirect_stdout(output),
            ):
                self.assertIsNone(run_task.main())
            trusted.assert_not_called()  # a dry run runs no candidate code unless asked
            self.assertIn("Candidate population: genetic tournament selection", output.getvalue())
            self.assertIn("Configured task solver: qaoa", output.getvalue())
            self.assertIn("no candidate code was run", output.getvalue())
            self.assertEqual((task / "program.py").read_bytes(), before_program)
            self.assertFalse((task / "runs").exists())

            # Asking for it is the only way the seed program runs in a dry run.
            asked = io.StringIO()
            report = {"requested": "report", "applied": False, "reason": "stub"}
            with (
                mock.patch.object(run_task, "_run_trusted_scoring", return_value=report) as asked_scoring,
                mock.patch.object(sys, "argv", argv + ["--trusted-scoring", "report"]),
                contextlib.redirect_stdout(asked),
            ):
                self.assertIsNone(run_task.main())
            self.assertEqual(asked_scoring.call_args.kwargs["mode"], "report")
            self.assertTrue(asked_scoring.call_args.kwargs["dry_run"])
            self.assertIn("no candidate code was run", asked.getvalue())


if __name__ == "__main__":
    unittest.main()
