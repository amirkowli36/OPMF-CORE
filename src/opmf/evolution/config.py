"""Configuration and validation for the numeric evolution engine."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class EvolutionConfig:
    """Bounds and resource limits for one numeric optimization run."""

    bounds: Mapping[str, tuple[int | float, int | float]]
    population_size: int = 8
    generations: int = 20
    mutation_rate: float = 1.0
    mutation_sigma: float = 0.1
    seed: int = 7
    maximize: bool = False
    max_evaluations: int | None = 1000

    def __post_init__(self) -> None:
        if not isinstance(self.bounds, Mapping) or not self.bounds:
            raise ValueError("bounds must be a non-empty mapping")

        normalized: dict[str, tuple[float, float]] = {}
        for name, pair in self.bounds.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("bound names must be non-empty strings")
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise ValueError(f"bounds[{name!r}] must contain (lower, upper)")
            lower, upper = pair
            if any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                for value in pair
            ):
                raise TypeError(f"bounds[{name!r}] values must be numeric")
            lower_value, upper_value = float(lower), float(upper)
            if not isfinite(lower_value) or not isfinite(upper_value):
                raise ValueError(f"bounds[{name!r}] values must be finite")
            if lower_value > upper_value:
                raise ValueError(f"bounds[{name!r}] lower value exceeds upper value")
            if not isfinite(upper_value - lower_value):
                raise ValueError(f"bounds[{name!r}] span is too large")
            normalized[name] = (lower_value, upper_value)

        object.__setattr__(self, "bounds", MappingProxyType(normalized))

        if isinstance(self.population_size, bool) or not isinstance(
            self.population_size, int
        ):
            raise TypeError("population_size must be an integer")
        if self.population_size < 1:
            raise ValueError("population_size must be at least 1")

        if isinstance(self.generations, bool) or not isinstance(self.generations, int):
            raise TypeError("generations must be an integer")
        if self.generations < 0:
            raise ValueError("generations cannot be negative")

        if isinstance(self.mutation_rate, bool) or not isinstance(
            self.mutation_rate, (int, float)
        ):
            raise TypeError("mutation_rate must be numeric")
        mutation_rate = float(self.mutation_rate)
        if not isfinite(mutation_rate) or not 0.0 <= mutation_rate <= 1.0:
            raise ValueError("mutation_rate must be between 0 and 1")
        object.__setattr__(self, "mutation_rate", mutation_rate)

        if isinstance(self.mutation_sigma, bool) or not isinstance(
            self.mutation_sigma, (int, float)
        ):
            raise TypeError("mutation_sigma must be numeric")
        mutation_sigma = float(self.mutation_sigma)
        if not isfinite(mutation_sigma) or mutation_sigma <= 0.0:
            raise ValueError("mutation_sigma must be finite and greater than 0")
        for name, (lower, upper) in normalized.items():
            if not isfinite((upper - lower) * mutation_sigma):
                raise ValueError(
                    f"mutation scale for bounds[{name!r}] is too large"
                )
        object.__setattr__(self, "mutation_sigma", mutation_sigma)

        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise TypeError("seed must be an integer")

        if not isinstance(self.maximize, bool):
            raise TypeError("maximize must be a boolean")

        if self.max_evaluations is not None:
            if isinstance(self.max_evaluations, bool) or not isinstance(
                self.max_evaluations, int
            ):
                raise TypeError("max_evaluations must be an integer or None")
            if self.max_evaluations < 1:
                raise ValueError("max_evaluations must be at least 1")
