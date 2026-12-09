"""Multi-source resource discovery orchestration."""

from __future__ import annotations

from collections.abc import Iterable

from opmf.resources.models import (
    ProviderFailure,
    ResourceCandidate,
    ResourceDiscoveryReport,
    ResourceKind,
    ResourceQuery,
)
from opmf.resources.providers import ResourceSearchProvider


class ResourceDiscoveryService:
    """Query all compatible host-configured providers and retain partial results."""

    def __init__(
        self,
        providers: Iterable[ResourceSearchProvider],
        *,
        max_candidates: int = 100,
    ) -> None:
        items = tuple(providers)
        provider_ids = [item.provider_id for item in items]
        if len(set(provider_ids)) != len(provider_ids):
            raise ValueError("resource provider IDs must be unique")
        if (
            isinstance(max_candidates, bool)
            or not isinstance(max_candidates, int)
            or not 1 <= max_candidates <= 500
        ):
            raise ValueError("max_candidates must be between 1 and 500")
        self.providers = items
        self.max_candidates = max_candidates

    def search(self, query: ResourceQuery) -> ResourceDiscoveryReport:
        if not isinstance(query, ResourceQuery):
            raise TypeError("query must be a ResourceQuery")
        candidates: list[ResourceCandidate] = []
        failures: list[ProviderFailure] = []
        seen: set[str] = set()

        for provider in self.providers:
            if not set(provider.supported_kinds).intersection(query.kinds):
                continue
            try:
                results = provider.search(query)
                for candidate in results:
                    if not isinstance(candidate, ResourceCandidate):
                        raise TypeError("provider returned a non-candidate result")
                    if candidate.provider_id != provider.provider_id:
                        raise ValueError("candidate provider ID does not match adapter")
                    if candidate.kind not in query.kinds:
                        raise ValueError("provider returned a kind not requested")
                    if candidate.candidate_id in seen:
                        continue
                    seen.add(candidate.candidate_id)
                    candidates.append(candidate)
                    if len(candidates) >= self.max_candidates:
                        break
            except Exception as exc:  # noqa: BLE001 - isolate provider failures
                failures.append(
                    ProviderFailure(
                        provider_id=provider.provider_id,
                        error_type=type(exc).__name__,
                    )
                )
            if len(candidates) >= self.max_candidates:
                break

        return ResourceDiscoveryReport(
            query=query,
            candidates=tuple(candidates),
            failures=tuple(failures),
        )


def parse_resource_kinds(values: object) -> tuple[ResourceKind, ...]:
    """Parse an untrusted JSON list into allowlisted resource kinds."""
    if not isinstance(values, list) or not values or len(values) > len(ResourceKind):
        raise ValueError("kinds must be a non-empty list of supported categories")
    try:
        result = tuple(ResourceKind(item) for item in values)
    except (TypeError, ValueError):
        raise ValueError("kinds contains an unsupported resource category") from None
    if len(set(result)) != len(result):
        raise ValueError("kinds must be unique")
    return result
