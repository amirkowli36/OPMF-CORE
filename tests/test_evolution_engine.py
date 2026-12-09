from __future__ import annotations

from collections.abc import Mapping

import pytest

from opmf.core import EvaluationResult
from opmf.evolution import EvolutionConfig, EvolutionEngine


class SphereObjective:
    def evaluate(self, parameters: Mapping[str, float]) -> EvaluationResult:
        return EvaluationResult(
            score=sum(value * value for value in parameters.values())
        )


def test_engine_improves_or_preserves_best_and_respects_bounds() -> None:
    config = EvolutionConfig(
        bounds={"x": (-5.0, 5.0), "y": (-5.0, 5.0)},
        population_size=6,
        generations=10,
        mutation_sigma=0.2,
        seed=42,
    )

    result = EvolutionEngine(config).run(
        {"x": 4.0, "y": -3.0},
        SphereObjective(),
    )

    assert result.best_candidate is not None
    assert result.best_evaluation is not None
    assert result.best_evaluation.score <= 25.0
    assert result.evaluation_count == 61
    assert result.generations_completed == 10
    assert all(
        -5.0 <= value <= 5.0
        for record in result.history
        for value in record.candidate.parameters.values()
    )


def test_identical_seed_and_inputs_produce_identical_search_history() -> None:
    config = EvolutionConfig(
        bounds={"x": (-5.0, 5.0)},
        population_size=4,
        generations=5,
        seed=123,
    )

    first = EvolutionEngine(config).run({"x": 3.5}, SphereObjective())
    second = EvolutionEngine(config).run({"x": 3.5}, SphereObjective())

    first_history = [
        (dict(record.candidate.parameters), record.evaluation.score)
        for record in first.history
    ]
    second_history = [
        (dict(record.candidate.parameters), record.evaluation.score)
        for record in second.history
    ]
    assert first_history == second_history


def test_engine_honors_evaluation_budget() -> None:
    config = EvolutionConfig(
        bounds={"x": (-2.0, 2.0)},
        population_size=4,
        generations=10,
        max_evaluations=6,
        seed=8,
    )

    result = EvolutionEngine(config).run({"x": 1.0}, SphereObjective())

    assert result.evaluation_count == 6
    assert result.generations_completed == 1
    assert result.stop_reason == "max_evaluations_reached"


def test_maximization_objective_is_supported() -> None:
    class MaximizeX:
        def evaluate(self, parameters: Mapping[str, float]) -> EvaluationResult:
            return EvaluationResult(score=parameters["x"])

    config = EvolutionConfig(
        bounds={"x": (-5.0, 5.0)},
        population_size=5,
        generations=4,
        mutation_sigma=0.3,
        seed=17,
        maximize=True,
    )

    result = EvolutionEngine(config).run({"x": -4.0}, MaximizeX())

    assert result.best_evaluation is not None
    assert result.best_evaluation.score >= -4.0


def test_evaluator_exceptions_are_recorded_and_search_continues() -> None:
    class IntermittentEvaluator:
        calls = 0

        def evaluate(self, parameters: Mapping[str, float]) -> EvaluationResult:
            self.calls += 1
            if self.calls == 3:
                raise RuntimeError("temporary evaluator failure")
            return EvaluationResult(score=parameters["x"] ** 2)

    config = EvolutionConfig(
        bounds={"x": (-3.0, 3.0)},
        population_size=3,
        generations=2,
        seed=5,
    )

    result = EvolutionEngine(config).run(
        {"x": 2.0},
        IntermittentEvaluator(),
    )

    assert result.evaluation_count == 7
    assert any(
        not record.evaluation.passed
        and "temporary evaluator failure" in (record.evaluation.reason or "")
        for record in result.history
    )
    assert result.best_candidate is not None


def test_failed_initial_evaluation_stops_without_a_best_candidate() -> None:
    class RejectAll:
        def evaluate(self, parameters: Mapping[str, float]) -> EvaluationResult:
            return EvaluationResult(
                score=None,
                passed=False,
                reason="objective is unavailable",
            )

    result = EvolutionEngine(
        EvolutionConfig(bounds={"x": (0.0, 1.0)})
    ).run({"x": 0.5}, RejectAll())

    assert result.best_candidate is None
    assert result.best_evaluation is None
    assert result.evaluation_count == 1
    assert result.stop_reason == "initial_evaluation_failed"


def test_initial_parameters_must_match_bounds_and_stay_inside_them() -> None:
    engine = EvolutionEngine(EvolutionConfig(bounds={"x": (0.0, 1.0)}))

    with pytest.raises(ValueError, match="missing"):
        engine.run({}, SphereObjective())

    with pytest.raises(ValueError, match="outside"):
        engine.run({"x": 2.0}, SphereObjective())


def test_candidate_parameter_mapping_is_immutable() -> None:
    config = EvolutionConfig(bounds={"x": (0.0, 1.0)})
    result = EvolutionEngine(config).run({"x": 0.5}, SphereObjective())

    assert result.best_candidate is not None
    with pytest.raises(TypeError):
        result.best_candidate.parameters["x"] = 0.25  # type: ignore[index]


def test_config_rejects_invalid_bounds_and_budgets() -> None:
    with pytest.raises(ValueError, match="lower value exceeds"):
        EvolutionConfig(bounds={"x": (2.0, 1.0)})

    with pytest.raises(ValueError, match="at least 1"):
        EvolutionConfig(bounds={"x": (0.0, 1.0)}, max_evaluations=0)
