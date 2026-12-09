"""Interfaces for trusted objective evaluators."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from opmf.core.models import EvaluationResult


class Evaluator(Protocol):
    """Evaluate numeric candidate parameters.

    Implementations are trusted application code. OPMF does not execute
    candidate-supplied Python, shell commands, or generated source code.
    """

    def evaluate(self, parameters: Mapping[str, float]) -> EvaluationResult:
        """Return a finite score, optional numeric metrics, and pass status."""
