"""Persistence interfaces for OpenEvolve run summaries."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from opmf.integrations.openevolve import OpenEvolveRunResult


class OpenEvolveRunStore(Protocol):
    """Storage interface for immutable OpenEvolve run summaries."""

    def save(self, result: OpenEvolveRunResult) -> str:
        """Persist one completed run and return its run identifier."""
        ...

    def get(self, run_id: str) -> dict[str, Any] | None:
        """Return a verified run summary, or None when it does not exist."""
        ...
