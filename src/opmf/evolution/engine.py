"""A bounded, deterministic evolutionary search engine."""

from __future__ import annotations

import random
from collections.abc import Mapping
from types import MappingProxyType
from uuid import uuid4

from opmf.core.models import (
    Candidate,
    EvaluationRecord,
    EvaluationResult,
    RunResult,
)
from opmf.evaluation.protocols import Evaluator
from opmf.evolution.config import EvolutionConfig
from opmf.evolution.mutation import GaussianMutation, MutationOperator
from opmf.evolution.selection import rank_records


class EvolutionEngine:
    """Run numeric, data-only evolution using mutation and elitist selection.

    The engine never executes candidate-supplied code. Evaluator implementations
    are trusted Python components and should not run untrusted code in-process.
    """

    def __init__(
        self,
        config: EvolutionConfig,
        *,
        mutation_operator: MutationOperator | None = None,
    ) -> None:
        self.config = config
        self.mutation_operator = mutation_operator or GaussianMutation()

    def run(
        self,
        initial_parameters: Mapping[str, int | float],
        evaluator: Evaluator,
    ) -> RunResult:
        """Evaluate an initial candidate and evolve a bounded population.

        Evaluation failures are recorded and skipped. An invalid initial candidate
        or invalid search input raises before the search starts.
        """
        self._validate_initial_parameters(initial_parameters)

        run_id = uuid4().hex
        rng = random.Random(self.config.seed)
        history: list[EvaluationRecord] = []
        population: list[EvaluationRecord] = []
        evaluator_name = (
            f"{type(evaluator).__module__}.{type(evaluator).__qualname__}"
        )
        configuration = MappingProxyType(
            {
                "bounds": tuple(
                    (name, lower, upper)
                    for name, (lower, upper) in self.config.bounds.items()
                ),
                "population_size": self.config.population_size,
                "generations": self.config.generations,
                "mutation_rate": self.config.mutation_rate,
                "mutation_sigma": self.config.mutation_sigma,
                "seed": self.config.seed,
                "maximize": self.config.maximize,
                "max_evaluations": self.config.max_evaluations,
            }
        )

        def evaluate(candidate: Candidate) -> EvaluationRecord:
            try:
                result = evaluator.evaluate(candidate.parameters)
                if not isinstance(result, EvaluationResult):
                    raise TypeError(
                        "evaluator.evaluate() must return EvaluationResult"
                    )
            except Exception as exc:  # noqa: BLE001 - evaluator failures must be recorded
                message = f"{type(exc).__name__}: {exc}"
                result = EvaluationResult(
                    score=None,
                    passed=False,
                    reason=message[:500],
                )

            record = EvaluationRecord(candidate=candidate, evaluation=result)
            history.append(record)
            return record

        initial = Candidate(
            candidate_id="candidate-000001",
            parameters=initial_parameters,
            generation=0,
        )
        initial_record = evaluate(initial)
        if initial_record.evaluation.passed:
            population.append(initial_record)
        else:
            return RunResult(
                run_id=run_id,
                best_candidate=None,
                best_evaluation=None,
                history=tuple(history),
                generations_completed=0,
                stop_reason="initial_evaluation_failed",
                configuration=configuration,
                evaluator_name=evaluator_name,
            )

        generations_completed = 0
        stop_reason = "generation_limit_reached"

        for generation in range(1, self.config.generations + 1):
            generation_complete = True

            for _ in range(self.config.population_size):
                if (
                    self.config.max_evaluations is not None
                    and len(history) >= self.config.max_evaluations
                ):
                    generation_complete = False
                    stop_reason = "max_evaluations_reached"
                    break

                ranked_population = rank_records(
                    population,
                    maximize=self.config.maximize,
                )
                tournament_size = min(3, len(ranked_population))
                contenders = rng.sample(ranked_population, k=tournament_size)
                parent_record = rank_records(
                    contenders,
                    maximize=self.config.maximize,
                )[0]

                candidate_id = f"candidate-{len(history) + 1:06d}"
                child = self.mutation_operator.mutate(
                    parent_record.candidate,
                    candidate_id=candidate_id,
                    generation=generation,
                    rng=rng,
                    config=self.config,
                )
                self._validate_candidate(
                    child,
                    expected_generation=generation,
                    expected_candidate_id=candidate_id,
                    expected_parent_id=parent_record.candidate.candidate_id,
                )

                child_record = evaluate(child)
                if child_record.evaluation.passed:
                    population = rank_records(
                        population + [child_record],
                        maximize=self.config.maximize,
                    )[: self.config.population_size]

            if generation_complete:
                generations_completed = generation
            else:
                break

        ranked_population = rank_records(
            population,
            maximize=self.config.maximize,
        )
        best = ranked_population[0] if ranked_population else None

        return RunResult(
            run_id=run_id,
            best_candidate=best.candidate if best else None,
            best_evaluation=best.evaluation if best else None,
            history=tuple(history),
            generations_completed=generations_completed,
            stop_reason=stop_reason,
            configuration=configuration,
            evaluator_name=evaluator_name,
        )

    def _validate_initial_parameters(
        self,
        parameters: Mapping[str, int | float],
    ) -> None:
        if not isinstance(parameters, Mapping):
            raise TypeError("initial_parameters must be a mapping")

        expected = set(self.config.bounds)
        actual = set(parameters)
        if actual != expected:
            missing = sorted(expected - actual)
            extra = sorted(repr(key) for key in actual - expected)
            raise ValueError(
                f"initial parameter names must match bounds; missing={missing}, "
                f"extra={extra}"
            )

        for name, value in parameters.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"initial_parameters[{name!r}] must be numeric")
            numeric = float(value)
            lower, upper = self.config.bounds[name]
            if not lower <= numeric <= upper:
                raise ValueError(
                    f"initial_parameters[{name!r}]={numeric} is outside "
                    f"the configured range [{lower}, {upper}]"
                )

    def _validate_candidate(
        self,
        candidate: Candidate,
        *,
        expected_generation: int,
        expected_candidate_id: str,
        expected_parent_id: str,
    ) -> None:
        if not isinstance(candidate, Candidate):
            raise TypeError("mutation operator must return a Candidate")
        if candidate.candidate_id != expected_candidate_id:
            raise ValueError("mutation operator returned an unexpected candidate ID")
        if candidate.parent_id != expected_parent_id:
            raise ValueError("mutation operator returned an incorrect parent ID")
        if candidate.generation != expected_generation:
            raise ValueError("mutation operator returned an unexpected generation")
        if set(candidate.parameters) != set(self.config.bounds):
            raise ValueError("mutated candidate parameters do not match configured bounds")

        for name, value in candidate.parameters.items():
            lower, upper = self.config.bounds[name]
            if not lower <= value <= upper:
                raise ValueError(
                    f"mutation operator produced {name!r} outside [{lower}, {upper}]"
                )
