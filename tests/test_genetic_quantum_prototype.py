"""Offline tests for the experimental neuroevolution/QAOA prototype."""

from __future__ import annotations

import unittest

from prototypes.genetic_quantum.neuroevolution import (
    PARAMETER_COUNT,
    EvolutionConfig,
    predict,
    run_evolution,
)
from prototypes.genetic_quantum.quantum import (
    HardwareAuthorizationRequired,
    MaxCutGraph,
    QAOAEvaluation,
    QAOAParameters,
    StatevectorSimulator,
    cut_value,
    evaluate_qaoa,
    exact_max_cut,
    grid_search_qaoa_p1,
)


class NeuroevolutionPrototypeTests(unittest.TestCase):
    def test_seeded_deep_network_learns_xor(self) -> None:
        result = run_evolution(
            seed=7,
            config=EvolutionConfig(
                population_size=64,
                generations=100,
                target_mean_squared_error=0.01,
            ),
        )
        self.assertEqual(PARAMETER_COUNT, 37)
        self.assertEqual(result.correct_examples, 4)
        self.assertLessEqual(result.mean_squared_error, 0.01)
        self.assertGreaterEqual(result.generations, 1)
        self.assertLessEqual(result.generations, 100)
        self.assertEqual(result.evaluations, result.generations * 64)
        self.assertEqual(len(result.best_loss_by_generation), result.generations)
        self.assertTrue(
            all(
                current <= previous
                for previous, current in zip(
                    result.best_loss_by_generation,
                    result.best_loss_by_generation[1:],
                )
            )
        )

    def test_same_seed_and_config_reproduce_exact_result(self) -> None:
        config = EvolutionConfig(population_size=32, generations=40)
        self.assertEqual(
            run_evolution(seed=19, config=config),
            run_evolution(seed=19, config=config),
        )

    def test_generation_and_evaluation_counts_exclude_unscored_population(self) -> None:
        result = run_evolution(
            seed=23,
            config=EvolutionConfig(
                population_size=16,
                generations=3,
                target_mean_squared_error=0.0,
                stop_on_target=False,
            ),
        )
        self.assertEqual(result.generations, 3)
        self.assertEqual(result.evaluations, 48)
        self.assertEqual(len(result.best_loss_by_generation), 3)

    def test_plateau_restart_experiment_is_seed_reproducible(self) -> None:
        config = EvolutionConfig(
            population_size=16,
            generations=20,
            mutation_probability=0.0,
            target_mean_squared_error=0.0,
            stagnation_patience=2,
            restart_fraction=0.25,
            stop_on_target=False,
        )
        first = run_evolution(seed=5, config=config)
        second = run_evolution(seed=5, config=config)
        self.assertEqual(first, second)
        self.assertEqual(first.evaluations, 16 * 20)
        self.assertTrue(
            all(1 <= generation < first.generations
                for generation in first.stagnation_restart_generations)
        )

    def test_config_rejects_non_finite_or_invalid_adaptive_settings(self) -> None:
        with self.assertRaises(ValueError):
            EvolutionConfig(initial_mutation_sigma=float("nan"))
        with self.assertRaises(ValueError):
            EvolutionConfig(restart_fraction=0.0)
        with self.assertRaises(ValueError):
            EvolutionConfig(stagnation_patience=-1)

    def test_network_rejects_invalid_shape(self) -> None:
        with self.assertRaises(ValueError):
            predict((0.0,), (0.0, 1.0))
        with self.assertRaises(ValueError):
            predict((0.0,) * PARAMETER_COUNT, (0.0,))


class QuantumInterfacePrototypeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.graph = MaxCutGraph(num_nodes=3, edges=((0, 1), (1, 2), (0, 2)))
        self.parameters = QAOAParameters(gammas=(0.8,), betas=(0.5,))

    def test_graph_canonicalization_and_cut_value(self) -> None:
        graph = MaxCutGraph(num_nodes=2, edges=((1, 0),))
        self.assertEqual(graph.edges, ((0, 1),))
        self.assertEqual(cut_value("01", graph), 1)
        self.assertEqual(cut_value("11", graph), 0)
        with self.assertRaises(ValueError):
            MaxCutGraph(num_nodes=2, edges=((0, 1), (1, 0)))
        with self.assertRaises(ValueError):
            cut_value("0x", graph)

    def test_exact_classical_maxcut_baseline_removes_complement_duplicates(self) -> None:
        optimum = exact_max_cut(self.graph)
        self.assertEqual(optimum.optimal_value, 2)
        self.assertEqual(optimum.assignments_evaluated, 4)
        self.assertEqual(len(optimum.optimal_bitstrings), 3)
        self.assertTrue(all(bitstring[0] == "0" for bitstring in optimum.optimal_bitstrings))
        with self.assertRaisesRegex(ValueError, "at most 20 nodes"):
            exact_max_cut(MaxCutGraph(num_nodes=21, edges=()))

    def test_qaoa_p1_grid_sweep_is_bounded_reproducible_and_classically_scored(self) -> None:
        first = grid_search_qaoa_p1(self.graph, grid_size=8)
        second = grid_search_qaoa_p1(self.graph, grid_size=8)
        self.assertEqual(first, second)
        self.assertEqual(first.evaluations, 64)
        self.assertEqual(len(first.parameters.gammas), 1)
        self.assertEqual(len(first.parameters.betas), 1)
        self.assertGreaterEqual(first.exact_mean_cut, 0.0)
        self.assertLessEqual(first.exact_mean_cut, exact_max_cut(self.graph).optimal_value)
        with self.assertRaisesRegex(ValueError, "at most 8 nodes"):
            grid_search_qaoa_p1(MaxCutGraph(num_nodes=9, edges=()), grid_size=2)

    def test_statevector_backend_is_deterministic_and_labeled_simulator(self) -> None:
        backend = StatevectorSimulator()
        first = evaluate_qaoa(backend, self.graph, self.parameters, shots=512, seed=7)
        second = evaluate_qaoa(backend, self.graph, self.parameters, shots=512, seed=7)
        self.assertEqual(first, second)
        self.assertEqual(first.backend_kind, "simulator")
        self.assertEqual(first.backend_name, "local-statevector")
        self.assertIsNotNone(first.exact_mean_cut)
        self.assertIsNone(first.job_id)
        self.assertEqual(sum(first.counts.values()), 512)
        self.assertGreaterEqual(first.exact_mean_cut or 0.0, 0.0)
        self.assertLessEqual(first.exact_mean_cut or 0.0, len(self.graph.edges))

    def test_zero_cost_phase_preserves_uniform_triangle_expectation(self) -> None:
        result = evaluate_qaoa(
            StatevectorSimulator(),
            self.graph,
            QAOAParameters(gammas=(0.0,), betas=(0.37,)),
            shots=2048,
            seed=11,
        )
        self.assertAlmostEqual(result.exact_mean_cut or 0.0, 1.5, places=12)

    def test_hardware_backend_is_not_called_without_separate_authorization(self) -> None:
        class FakeHardwareBackend:
            kind = "hardware"
            backend_name = "fake-test-only"

            def __init__(self) -> None:
                self.called = False

            def evaluate(self, graph, parameters, *, shots, seed):
                self.called = True
                return QAOAEvaluation(
                    backend_name=self.backend_name,
                    backend_kind="hardware",
                    shots=shots,
                    counts={"010": shots},
                    sampled_mean_cut=2.0,
                    job_id="fake-no-network-test",
                )

        backend = FakeHardwareBackend()
        with self.assertRaises(HardwareAuthorizationRequired):
            evaluate_qaoa(backend, self.graph, self.parameters, shots=8)
        self.assertFalse(backend.called)

        # This is an in-memory fake used only to exercise the adapter contract;
        # it does not contact a provider or submit a quantum job.
        result = evaluate_qaoa(
            backend,
            self.graph,
            self.parameters,
            shots=8,
            hardware_authorized=True,
        )
        self.assertTrue(backend.called)
        self.assertEqual(result.job_id, "fake-no-network-test")

    def test_backend_cannot_supply_a_mean_that_disagrees_with_its_samples(self) -> None:
        class InconsistentSimulator:
            kind = "simulator"
            backend_name = "bad-local-test-double"

            def evaluate(self, graph, parameters, *, shots, seed):
                return QAOAEvaluation(
                    backend_name=self.backend_name,
                    backend_kind="simulator",
                    shots=shots,
                    counts={"000": shots},
                    sampled_mean_cut=2.0,
                )

        with self.assertRaisesRegex(ValueError, "inconsistent with returned counts"):
            evaluate_qaoa(
                InconsistentSimulator(),
                self.graph,
                self.parameters,
                shots=4,
            )

    def test_qaoa_parameter_vectors_must_be_finite_and_matched(self) -> None:
        with self.assertRaises(ValueError):
            QAOAParameters(gammas=(0.1,), betas=())
        with self.assertRaises(ValueError):
            QAOAParameters(gammas=(float("nan"),), betas=(0.2,))


if __name__ == "__main__":
    unittest.main()
