"""Validated data models shared by the OPMF runtime."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from types import MappingProxyType


def _freeze_numeric_mapping(
    values: Mapping[str, int | float],
    *,
    label: str,
    allow_empty: bool,
) -> Mapping[str, float]:
    if not isinstance(values, Mapping):
        raise TypeError(f"{label} must be a mapping")

    copied: dict[str, float] = {}
    for key, value in values.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"{label} keys must be non-empty strings")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{label}[{key!r}] must be a number")
        number = float(value)
        if not isfinite(number):
            raise ValueError(f"{label}[{key!r}] must be finite")
        copied[key] = number

    if not allow_empty and not copied:
        raise ValueError(f"{label} cannot be empty")

    return MappingProxyType(copied)


@dataclass(frozen=True, slots=True)
class Candidate:
    """A data-only candidate; it never contains executable source code."""

    candidate_id: str
    parameters: Mapping[str, int | float]
    generation: int = 0
    parent_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.candidate_id, str) or not self.candidate_id.strip():
            raise ValueError("candidate_id must be a non-empty string")
        if isinstance(self.generation, bool) or not isinstance(self.generation, int):
            raise TypeError("generation must be an integer")
        if self.generation < 0:
            raise ValueError("generation cannot be negative")
        if self.parent_id is not None and (
            not isinstance(self.parent_id, str) or not self.parent_id.strip()
        ):
            raise ValueError("parent_id must be a non-empty string or None")

        frozen = _freeze_numeric_mapping(
            self.parameters,
            label="parameters",
            allow_empty=False,
        )
        object.__setattr__(self, "parameters", frozen)


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Numeric objective result produced by a trusted evaluator."""

    score: float | None
    metrics: Mapping[str, int | float] = field(default_factory=dict)
    passed: bool = True
    reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.passed, bool):
            raise TypeError("passed must be a boolean")
        if self.reason is not None and not isinstance(self.reason, str):
            raise TypeError("reason must be a string or None")

        if self.score is not None:
            if isinstance(self.score, bool) or not isinstance(self.score, (int, float)):
                raise TypeError("score must be a number or None")
            score = float(self.score)
            if not isfinite(score):
                raise ValueError("score must be finite")
            object.__setattr__(self, "score", score)

        if self.passed and self.score is None:
            raise ValueError("a successful evaluation requires a numeric score")

        if not self.passed and not self.reason:
            object.__setattr__(self, "reason", "Evaluator rejected the candidate.")

        frozen_metrics = _freeze_numeric_mapping(
            self.metrics,
            label="metrics",
            allow_empty=True,
        )
        object.__setattr__(self, "metrics", frozen_metrics)


@dataclass(frozen=True, slots=True)
class EvaluationRecord:
    """One candidate and the result returned by its evaluator."""

    candidate: Candidate
    evaluation: EvaluationResult

    def __post_init__(self) -> None:
        if not isinstance(self.candidate, Candidate):
            raise TypeError("candidate must be a Candidate")
        if not isinstance(self.evaluation, EvaluationResult):
            raise TypeError("evaluation must be an EvaluationResult")


@dataclass(frozen=True, slots=True)
class RunResult:
    """Complete, in-memory result of one bounded evolution run."""

    run_id: str
    best_candidate: Candidate | None
    best_evaluation: EvaluationResult | None
    history: tuple[EvaluationRecord, ...]
    generations_completed: int
    stop_reason: str
    configuration: Mapping[str, object] = field(default_factory=dict)
    evaluator_name: str = "unspecified"

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, str) or not self.run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        if (self.best_candidate is None) != (self.best_evaluation is None):
            raise ValueError("best_candidate and best_evaluation must both be set or None")
        if self.best_evaluation is not None and not self.best_evaluation.passed:
            raise ValueError("the best evaluation must be successful")
        if isinstance(self.generations_completed, bool) or not isinstance(
            self.generations_completed, int
        ):
            raise TypeError("generations_completed must be an integer")
        if self.generations_completed < 0:
            raise ValueError("generations_completed cannot be negative")
        if not isinstance(self.stop_reason, str) or not self.stop_reason.strip():
            raise ValueError("stop_reason must be a non-empty string")
        if not isinstance(self.configuration, Mapping):
            raise TypeError("configuration must be a mapping")
        if not isinstance(self.evaluator_name, str) or not self.evaluator_name.strip():
            raise ValueError("evaluator_name must be a non-empty string")

        history = tuple(self.history)
        if any(not isinstance(record, EvaluationRecord) for record in history):
            raise TypeError("history must contain EvaluationRecord objects")
        object.__setattr__(self, "history", history)
        object.__setattr__(
            self,
            "configuration",
            MappingProxyType(dict(self.configuration)),
        )

    @property
    def evaluation_count(self) -> int:
        return len(self.history)
