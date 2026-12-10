"""Worker handlers for metadata-based and natural-language product builds."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from opmf.memory.jobs import Job
from opmf.products.factory import ProductBuildFactory
from opmf.products.models import ProductSpec
from opmf.products.request_router import ProductRequestCoordinator
from opmf.resources import ResourceDiscoveryService


def create_customer_product_handler(
    factory: ProductBuildFactory,
) -> Callable[[Job], Mapping[str, object]]:
    """Create an idempotent handler for explicit customer.generate jobs.

    The job payload is limited to product metadata. Secrets, endpoints, output
    directories, shell commands, and model configuration remain host-owned.
    """
    if not isinstance(factory, ProductBuildFactory):
        raise TypeError("factory must be a ProductBuildFactory")

    def handle(job: Job) -> Mapping[str, object]:
        if job.job_type != "customer.generate":
            raise ValueError("handler only accepts customer.generate jobs")
        if (
            isinstance(job.max_attempts, bool)
            or not isinstance(job.max_attempts, int)
            or not 1 <= job.max_attempts <= 3
        ):
            raise ValueError("customer product jobs must allow 1-3 attempts")

        spec = ProductSpec.from_mapping(job.payload)
        expected_key = f"customer:{spec.request_id}"
        if job.idempotency_key != expected_key:
            raise ValueError("customer product job has an invalid idempotency key")

        return factory.build(spec).to_dict()

    return handle


def create_customer_product_request_handler(
    factory: ProductBuildFactory,
) -> Callable[[Job], Mapping[str, object]]:
    """Create an idempotent handler that resolves a natural-language request.

    The request ID is supplied by the durable queue producer and remains stable
    across retries. The worker accepts no customer-controlled paths, commands,
    dependencies, credentials, model configuration, or capability definitions.
    """
    if not isinstance(factory, ProductBuildFactory):
        raise TypeError("factory must be a ProductBuildFactory")

    def handle(job: Job) -> Mapping[str, object]:
        if job.job_type != "customer.request":
            raise ValueError("handler only accepts customer.request jobs")
        if (
            isinstance(job.max_attempts, bool)
            or not isinstance(job.max_attempts, int)
            or not 1 <= job.max_attempts <= 3
        ):
            raise ValueError("customer request jobs must allow 1-3 attempts")
        if set(job.payload) != {"request_id", "request_text"}:
            raise ValueError(
                "customer request payload must contain request_id and request_text"
            )

        request_id = job.payload["request_id"]
        request_text = job.payload["request_text"]
        expected_key = f"customer-request:{request_id}"
        if job.idempotency_key != expected_key:
            raise ValueError("customer request job has an invalid idempotency key")
        if not isinstance(request_text, str):
            raise TypeError("request_text must be a string")

        return factory.build_from_request(
            request_text,
            request_id=request_id,
        ).to_dict()

    return handle


def create_autonomous_customer_request_handler(
    factory: ProductBuildFactory,
    discovery_service: ResourceDiscoveryService,
) -> Callable[[Job], Mapping[str, object]]:
    """Route a customer request to a product build or automatic resource discovery.

    The factory and discovery service are host-configured. Provider credentials,
    endpoints, allowed sources, and network settings are never job-controlled.
    """
    from uuid import UUID

    if not isinstance(factory, ProductBuildFactory):
        raise TypeError("factory must be a ProductBuildFactory")
    if not isinstance(discovery_service, ResourceDiscoveryService):
        raise TypeError("discovery_service must be a ResourceDiscoveryService")

    coordinator = ProductRequestCoordinator(factory, discovery_service)

    def handle(job: Job) -> Mapping[str, object]:
        if job.job_type != "customer.autonomous_request":
            raise ValueError(
                "handler only accepts customer.autonomous_request jobs"
            )
        if (
            isinstance(job.max_attempts, bool)
            or not isinstance(job.max_attempts, int)
            or not 1 <= job.max_attempts <= 3
        ):
            raise ValueError("autonomous customer jobs must allow 1-3 attempts")
        if set(job.payload) != {"request_id", "request_text"}:
            raise ValueError(
                "autonomous customer payload must contain request_id and request_text"
            )

        request_id = job.payload["request_id"]
        request_text = job.payload["request_text"]
        if not isinstance(request_id, str):
            raise TypeError("request_id must be a UUID string")
        try:
            canonical_id = str(UUID(request_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("request_id must be a canonical UUID") from None
        if canonical_id != request_id:
            raise ValueError("request_id must use canonical UUID formatting")
        if job.idempotency_key != f"customer-autonomous-request:{request_id}":
            raise ValueError("autonomous customer job has an invalid idempotency key")
        if not isinstance(request_text, str):
            raise TypeError("request_text must be a string")

        return coordinator.handle(
            request_text,
            request_id=request_id,
        ).to_dict()

    return handle
