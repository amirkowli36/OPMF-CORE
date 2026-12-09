"""Worker handler for deterministic customer product builds."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from opmf.memory.jobs import Job
from opmf.products.factory import ProductBuildFactory
from opmf.products.models import ProductSpec


def create_customer_product_handler(
    factory: ProductBuildFactory,
) -> Callable[[Job], Mapping[str, Any]]:
    """Create an idempotent handler for customer.generate jobs.

    The job payload is limited to product metadata. Secrets, endpoints, output
    directories, shell commands, and model configuration remain host-owned.
    """
    if not isinstance(factory, ProductBuildFactory):
        raise TypeError("factory must be a ProductBuildFactory")

    def handle(job: Job) -> Mapping[str, Any]:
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
