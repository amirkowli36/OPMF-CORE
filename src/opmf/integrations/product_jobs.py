"""Worker handlers for metadata-based and natural-language product builds."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from opmf.memory.jobs import Job
from opmf.products.factory import ProductBuildFactory
from opmf.products.models import ProductSpec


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
            raise ValueError("request_text must be a string")

        return factory.build_from_request(
            request_text,
            request_id=request_id,
        ).to_dict()

    return handle
