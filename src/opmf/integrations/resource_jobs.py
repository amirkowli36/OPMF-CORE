"""Durable worker handler for host-configured multi-source discovery."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

from opmf.memory.jobs import Job
from opmf.resources.models import ResourceQuery
from opmf.resources.service import ResourceDiscoveryService, parse_resource_kinds


def create_resource_discovery_handler(
    service: ResourceDiscoveryService,
) -> Callable[[Job], Mapping[str, Any]]:
    """Create a read-only discovery handler with a strict, secret-free payload.

    Provider credentials, endpoints, source allowlists, and network settings are
    injected into the service by the host, never supplied by the requesting agent.
    """
    if not isinstance(service, ResourceDiscoveryService):
        raise TypeError("service must be a ResourceDiscoveryService")

    def handle(job: Job) -> Mapping[str, Any]:
        if job.job_type != "resource.discover":
            raise ValueError("handler only accepts resource.discover jobs")
        if (
            isinstance(job.max_attempts, bool)
            or not isinstance(job.max_attempts, int)
            or not 1 <= job.max_attempts <= 3
        ):
            raise ValueError("resource discovery jobs must allow 1-3 attempts")
        if set(job.payload) != {"request_id", "query", "kinds"}:
            raise ValueError(
                "resource discovery payload must contain request_id, query, and kinds"
            )

        request_id = job.payload["request_id"]
        query_text = job.payload["query"]
        if not isinstance(request_id, str):
            raise TypeError("request_id must be a UUID string")
        try:
            canonical_id = str(UUID(request_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("request_id must be a canonical UUID") from None
        if canonical_id != request_id:
            raise ValueError("request_id must use canonical UUID formatting")
        if job.idempotency_key != f"resources:{request_id}":
            raise ValueError("resource discovery job has an invalid idempotency key")
        if not isinstance(query_text, str):
            raise TypeError("query must be a string")

        query = ResourceQuery(
            query=query_text,
            kinds=parse_resource_kinds(job.payload["kinds"]),
        )
        return service.search(query).to_dict()

    return handle
