from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

POSTGRES_URL = os.environ.get("OPMF_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not POSTGRES_URL,
    reason="PostgreSQL integration service is not configured",
)


@pytest.fixture
def postgres_jobs() -> Any:
    sqlalchemy = pytest.importorskip("sqlalchemy")
    pytest.importorskip("psycopg")
    from opmf.memory.postgres import PostgresJobStore

    engine = sqlalchemy.create_engine(POSTGRES_URL, pool_pre_ping=True)
    schema = "opmf_jobs_" + uuid4().hex[:12]
    store = PostgresJobStore(engine=engine, schema=schema)
    try:
        yield store
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        engine.dispose()


def test_postgres_job_enqueue_is_idempotent_and_rejects_key_reuse(
    postgres_jobs: Any,
) -> None:
    from opmf.memory.jobs import IdempotencyConflictError

    store = postgres_jobs
    first = store.enqueue(
        "customer.generate",
        {"product": "telegram-support"},
        idempotency_key="customer-order-001",
    )
    duplicate = store.enqueue(
        "customer.generate",
        {"product": "telegram-support"},
        idempotency_key="customer-order-001",
    )

    assert duplicate.job_id == first.job_id
    assert duplicate.status == "queued"
    with pytest.raises(IdempotencyConflictError):
        store.enqueue(
            "customer.generate",
            {"product": "different-product"},
            idempotency_key="customer-order-001",
        )


def test_postgres_job_claim_is_exclusive_and_completion_checks_owner(
    postgres_jobs: Any,
) -> None:
    from opmf.memory.jobs import LeaseLostError

    store = postgres_jobs
    job = store.enqueue(
        "self.evolve",
        {"target": "tests"},
        idempotency_key="evolution-order-001",
    )

    claimed = store.claim_next("worker-a", lease_seconds=30)

    assert claimed is not None
    assert claimed.job_id == job.job_id
    assert claimed.status == "running"
    assert claimed.attempts == 1
    assert store.claim_next("worker-b", lease_seconds=30) is None
    assert store.renew_lease(job.job_id, "worker-b", lease_seconds=30) is False
    with pytest.raises(LeaseLostError):
        store.complete(job.job_id, "worker-b", {"done": True})

    store.complete(job.job_id, "worker-a", {"candidate": "verified"})
    saved = store.get(job.job_id)
    assert saved is not None
    assert saved.status == "succeeded"
    assert saved.result == {"candidate": "verified"}


def test_postgres_job_expired_lease_is_recovered_and_exhausted_job_is_closed(
    postgres_jobs: Any,
) -> None:
    from sqlalchemy import update

    store = postgres_jobs
    job = store.enqueue(
        "self.recover",
        {},
        idempotency_key="recovery-order-001",
        max_attempts=2,
    )
    first = store.claim_next("worker-a", lease_seconds=30)
    assert first is not None

    with store.engine.begin() as connection:
        connection.execute(
            update(store.table)
            .where(store.table.c.job_id == job.job_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )

    second = store.claim_next("worker-b", lease_seconds=30)
    assert second is not None
    assert second.job_id == job.job_id
    assert second.attempts == 2
    assert second.claimed_by == "worker-b"

    with store.engine.begin() as connection:
        connection.execute(
            update(store.table)
            .where(store.table.c.job_id == job.job_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )

    assert store.claim_next("worker-c", lease_seconds=30) is None
    saved = store.get(job.job_id)
    assert saved is not None
    assert saved.status == "failed"
    assert saved.last_error_type == "LeaseExpired"


def test_postgres_job_failure_retries_then_becomes_terminal(
    postgres_jobs: Any,
) -> None:
    store = postgres_jobs
    job = store.enqueue(
        "customer.retry",
        {},
        idempotency_key="retry-order-001",
        max_attempts=2,
    )

    first = store.claim_next("worker-a", lease_seconds=30)
    assert first is not None
    assert store.fail(
        job.job_id,
        "worker-a",
        error_type="RuntimeError",
        retry_delay_seconds=0,
    ) == "queued"

    second = store.claim_next("worker-b", lease_seconds=30)
    assert second is not None and second.attempts == 2
    assert store.fail(
        job.job_id,
        "worker-b",
        error_type="RuntimeError",
        retry_delay_seconds=0,
    ) == "failed"

    saved = store.get(job.job_id)
    assert saved is not None
    assert saved.status == "failed"
    assert saved.last_error_type == "RuntimeError"


def test_postgres_expired_lease_owner_cannot_renew_or_complete(
    postgres_jobs: Any,
) -> None:
    from sqlalchemy import update

    from opmf.memory.jobs import LeaseLostError

    store = postgres_jobs
    job = store.enqueue(
        "self.expired-owner",
        {},
        idempotency_key="expired-owner-order-001",
    )
    claimed = store.claim_next("worker-a", lease_seconds=30)
    assert claimed is not None

    with store.engine.begin() as connection:
        connection.execute(
            update(store.table)
            .where(store.table.c.job_id == job.job_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )

    assert store.renew_lease(job.job_id, "worker-a", lease_seconds=30) is False
    with pytest.raises(LeaseLostError):
        store.complete(job.job_id, "worker-a", {"must_not_complete": True})
    with pytest.raises(LeaseLostError):
        store.fail(
            job.job_id,
            "worker-a",
            error_type="RuntimeError",
            retry_delay_seconds=0,
        )
