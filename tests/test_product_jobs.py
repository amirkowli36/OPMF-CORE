from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from opmf.integrations.product_jobs import create_customer_product_handler
from opmf.memory.jobs import Job
from opmf.products import ProductBuildFactory


class PassingValidator:
    def validate(self, workspace: Path) -> dict[str, str]:
        return {"status": "passed", "engine": "test-double"}


def test_customer_product_handler_builds_an_idempotent_project(
    tmp_path: Path,
) -> None:
    request_id = "7e47e8f4-c486-42c6-9eb3-3cd1e7a65a91"
    now = datetime.now(UTC)
    job = Job(
        job_id=str(uuid4()),
        job_type="customer.generate",
        idempotency_key=f"customer:{request_id}",
        payload={
            "request_id": request_id,
            "product_type": "telegram.ai_support",
            "project_name": "store_support_bot",
            "display_name": "Store Support",
            "description": "Test customer request.",
        },
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
        claimed_by="worker-01",
        lease_expires_at=now + timedelta(minutes=5),
    )
    factory = ProductBuildFactory(tmp_path, validator=PassingValidator())
    handler = create_customer_product_handler(factory)

    first = handler(job)
    second = handler(job)

    assert first["request_id"] == request_id
    assert first["archive_sha256"] == second["archive_sha256"]
    assert first["reused_existing"] is False
    assert second["reused_existing"] is True


def test_customer_product_handler_rejects_secret_payloads(
    tmp_path: Path,
) -> None:
    request_id = "7e47e8f4-c486-42c6-9eb3-3cd1e7a65a91"
    now = datetime.now(UTC)
    job = Job(
        job_id=str(uuid4()),
        job_type="customer.generate",
        idempotency_key=f"customer:{request_id}",
        payload={
            "request_id": request_id,
            "product_type": "telegram.ai_support",
            "project_name": "store_support_bot",
            "display_name": "Store Support",
            "description": "Test customer request.",
            "LLM_API_KEY": "not-allowed",
        },
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
        claimed_by="worker-01",
        lease_expires_at=now + timedelta(minutes=5),
    )
    handler = create_customer_product_handler(
        ProductBuildFactory(tmp_path, validator=PassingValidator())
    )

    with pytest.raises(ValueError, match="exactly"):
        handler(job)



def test_customer_product_handler_builds_instagram_template(tmp_path: Path) -> None:
    request_id = "a8b9b4f4-1b62-4f2f-9d50-51e7d2d57a0d"
    now = datetime.now(UTC)
    job = Job(
        job_id=str(uuid4()),
        job_type="customer.generate",
        idempotency_key=f"customer:{request_id}",
        payload={
            "request_id": request_id,
            "product_type": "instagram.dm_support",
            "project_name": "instagram_support_bot",
            "display_name": "Instagram Support",
            "description": "Official Instagram DM support.",
        },
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
        claimed_by="worker-01",
        lease_expires_at=now + timedelta(minutes=5),
    )
    handler = create_customer_product_handler(
        ProductBuildFactory(tmp_path, validator=PassingValidator())
    )

    result = handler(job)

    assert result["product_type"] == "instagram.dm_support"
    assert result["archive_sha256"]
