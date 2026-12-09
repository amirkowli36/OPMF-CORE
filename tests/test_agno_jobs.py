from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from opmf.integrations.agno_jobs import create_job_toolkit
from opmf.memory.jobs import Job

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("agno") is None,
    reason="Agno runtime extra is not installed",
)


class FakeJobStore:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}

    def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
        max_attempts: int = 3,
        available_at: datetime | None = None,
    ) -> Job:
        for existing in self.jobs.values():
            if existing.idempotency_key == idempotency_key:
                return existing
        now = datetime.now(UTC)
        job = Job(
            job_id=str(uuid4()),
            job_type=job_type,
            idempotency_key=idempotency_key,
            payload=payload,
            status="queued",
            attempts=0,
            max_attempts=max_attempts,
            created_at=now,
            updated_at=now,
            available_at=available_at or now,
        )
        self.jobs[job.job_id] = job
        return job

    def claim_next(self, worker_id: str, *, lease_seconds: int) -> Job | None:
        raise NotImplementedError

    def renew_lease(
        self, job_id: str, worker_id: str, *, lease_seconds: int
    ) -> bool:
        raise NotImplementedError

    def complete(
        self, job_id: str, worker_id: str, result: dict[str, Any]
    ) -> None:
        raise NotImplementedError

    def fail(
        self,
        job_id: str,
        worker_id: str,
        *,
        error_type: str,
        retry_delay_seconds: int,
    ) -> str:
        raise NotImplementedError

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)


def test_agno_job_toolkit_exposes_only_submit_and_show() -> None:
    store = FakeJobStore()
    toolkit = create_job_toolkit(
        store,  # type: ignore[arg-type]
        allowed_job_types={"customer.generate"},
        max_attempts=2,
    )

    assert toolkit.name == "opmf_jobs"
    assert set(toolkit.get_functions()) == {"submit_job", "show_job"}

    submitted = toolkit.submit_job(
        "customer.generate",
        {"product": "telegram-support"},
        "customer-request-001",
    )
    shown = toolkit.show_job(submitted["job_id"])

    assert submitted["status"] == "queued"
    assert shown["found"] is True
    assert shown["job_type"] == "customer.generate"
    assert shown["max_attempts"] == 2


def test_agno_job_toolkit_rejects_unallowlisted_job_type() -> None:
    toolkit = create_job_toolkit(
        FakeJobStore(),  # type: ignore[arg-type]
        allowed_job_types={"self.evolve"},
    )

    with pytest.raises(ValueError, match="not enabled"):
        toolkit.submit_job("customer.generate", {}, "not-allowed-001")


def test_agno_job_toolkit_rejects_empty_allowlist() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        create_job_toolkit(FakeJobStore(), allowed_job_types=set())  # type: ignore[arg-type]
