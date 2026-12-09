"""Data-only mutation operators for numeric candidates."""

from __future__ import annotations

import random
from typing import Protocol

from opmf.core.models import Candidate
from opmf.evolution.config import EvolutionConfig


class MutationOperator(Protocol):
    """Interface for deterministic, bounded candidate mutation."""

    def mutate(
        self,
        parent: Candidate,
        *,
        candidate_id: str,
        generation: int,
        rng: random.Random,
        config: EvolutionConfig,
    ) -> Candidate:
        """Return a new candidate without modifying the parent."""


class GaussianMutation:
    """Perturb numeric parameters and clamp every value to configured bounds."""

    def mutate(
        self,
        parent: Candidate,
        *,
        candidate_id: str,
        generation: int,
        rng: random.Random,
        config: EvolutionConfig,
    ) -> Candidate:
        parameters: dict[str, float] = {}
        mutable_names = [
            name
            for name, (lower, upper) in config.bounds.items()
            if upper > lower
        ]

        for name, (lower, upper) in config.bounds.items():
            current = float(parent.parameters[name])
            if upper == lower or rng.random() >= config.mutation_rate:
                parameters[name] = current
                continue

            standard_deviation = (upper - lower) * config.mutation_sigma
            proposed = current + rng.gauss(0.0, standard_deviation)
            parameters[name] = min(upper, max(lower, proposed))

        changed = any(
            parameters[name] != float(parent.parameters[name])
            for name in config.bounds
        )

        # Avoid wasting evaluations on identical candidates when mutation is enabled.
        if not changed and config.mutation_rate > 0.0 and mutable_names:
            name = rng.choice(mutable_names)
            lower, upper = config.bounds[name]
            current = float(parent.parameters[name])
            standard_deviation = (upper - lower) * config.mutation_sigma
            proposed = current + rng.gauss(0.0, standard_deviation)
            bounded = min(upper, max(lower, proposed))
            if bounded == current:
                bounded = upper if current < upper else lower
            parameters[name] = bounded

        return Candidate(
            candidate_id=candidate_id,
            parameters=parameters,
            generation=generation,
            parent_id=parent.candidate_id,
        )
