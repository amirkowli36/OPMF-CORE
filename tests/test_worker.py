from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any
from uuid import uuid4

import pytest

from opmf.integrations.worker import Worker
from opmf.memory.jobs import Job, LeaseLostError


class FakeJobStore:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.fail_calls: list[tuple[str, str]] = []

    def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
        max_attempts: int = 3,
        available_at: datetime | None = None,
    ) -> Job:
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
        now = datetime.now(UTC)
        ready = sorted(
            (
                job
                for job in self.jobs.values()
                if (
                    job.status == "queued" and job.available_at <= now
                )
                or (
                    job.status == "running"
                    and job.lease_expires_at is not None
                    and job.lease_expires_at <= now
                )
            ),
            key=lambda job: job.created_at,
        )
        if not ready:
            return None
        job = ready[0]
        if job.attempts >= job.max_attempts:
            self.jobs[job.job_id] = replace(job, status="failed")
            return None
        claimed = replace(
            job,
            status="running",
            attempts=job.attempts + 1,
            claimed_by=worker_id,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            updated_at=now,
        )
        self.jobs[job.job_id] = claimed
        return claimed

    def renew_lease(
        self, job_id: str, worker_id: str, *, lease_seconds: int
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.status != "running" or job.claimed_by != worker_id:
            return False
        now = datetime.now(UTC)
        self.jobs[job_id] = replace(
            job,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            updated_at=now,
        )
        return True

    def complete(
        self, job_id: str, worker_id: str, result: dict[str, Any]
    ) -> None:
        job = self.jobs[job_id]
        if job.status != "running" or job.claimed_by != worker_id:
            raise LeaseLostError(job_id)
        self.jobs[job_id] = replace(
            job,
            status="succeeded",
            result=result,
            claimed_by=None,
            lease_expires_at=None,
            updated_at=datetime.now(UTC),
        )

    def fail(
        self,
        job_id: str,
        worker_id: str,
        *,
        error_type: str,
        retry_delay_seconds: int,
    ) -> str:
        job = self.jobs[job_id]
        if job.status != "running" or job.claimed_by != worker_id:
            raise LeaseLostError(job_id)
        status = "failed" if job.attempts >= job.max_attempts else "queued"
        self.jobs[job_id] = replace(
            job,
            status=status,
            available_at=datetime.now(UTC)
            + timedelta(seconds=retry_delay_seconds),
            claimed_by=None,
            lease_expires_at=None,
            last_error_type=error_type,
            updated_at=datetime.now(UTC),
        )
        self.fail_calls.append((job_id, error_type))
        return status

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)


def test_worker_claims_executes_and_persists_success() -> None:
    store = FakeJobStore()
    job = store.enqueue(
        "self.check",
        {"scope": "unit-test"},
        idempotency_key="worker-success-1",
    )
    worker = Worker(
        store,
        {"self.check": lambda current: {"processed": current.payload["scope"]}},
        worker_id="worker-a",
    )

    outcome = worker.run_once()

    assert outcome is not None
    assert outcome.status == "succeeded"
    saved = store.get(job.job_id)
    assert saved is not None
    assert saved.status == "succeeded"
    assert saved.attempts == 1
    assert saved.result == {"processed": "unit-test"}


def test_worker_requeues_then_marks_job_failed_after_final_attempt() -> None:
    store = FakeJobStore()
    job = store.enqueue(
        "self.flaky",
        {},
        idempotency_key="worker-retry-1",
        max_attempts=2,
    )

    def fail(_: Job) -> dict[str, Any]:
        raise RuntimeError("sensitive exception message must not be persisted")

    worker = Worker(
        store,
        {"self.flaky": fail},
        worker_id="worker-a",
        retry_delay_seconds=0,
    )

    first = worker.run_once()
    second = worker.run_once()

    assert first is not None and first.status == "queued"
    assert second is not None and second.status == "failed"
    saved = store.get(job.job_id)
    assert saved is not None
    assert saved.status == "failed"
    assert saved.attempts == 2
    assert saved.last_error_type == "RuntimeError"
    assert all("sensitive" not in error for _, error in store.fail_calls)


def test_worker_rejects_non_json_results_and_retries() -> None:
    store = FakeJobStore()
    job = store.enqueue(
        "self.invalid-result",
        {},
        idempotency_key="worker-invalid-result-1",
    )
    worker = Worker(
        store,
        {"self.invalid-result": lambda _: {"score": float("nan")}},
        worker_id="worker-a",
        retry_delay_seconds=0,
    )

    outcome = worker.run_once()

    assert outcome is not None and outcome.status == "queued"
    saved = store.get(job.job_id)
    assert saved is not None
    assert saved.last_error_type == "ValueError"


def test_worker_only_executes_host_registered_job_types() -> None:
    store = FakeJobStore()
    job = store.enqueue(
        "unregistered.job",
        {},
        idempotency_key="worker-unregistered-1",
        max_attempts=1,
    )
    worker = Worker(store, {"known.job": lambda _: {}}, worker_id="worker-a")

    outcome = worker.run_once()

    assert outcome is not None and outcome.status == "failed"
    assert outcome.error_type == "LookupError"
    assert store.get(job.job_id).status == "failed"  # type: ignore[union-attr]


def test_worker_run_forever_stops_when_event_is_set_by_handler() -> None:
    store = FakeJobStore()
    stop = Event()
    store.enqueue(
        "self.stop",
        {},
        idempotency_key="worker-stop-1",
    )

    def stop_after_one(_: Job) -> dict[str, Any]:
        stop.set()
        return {"stopped": True}

    worker = Worker(
        store,
        {"self.stop": stop_after_one},
        worker_id="worker-a",
        poll_interval_seconds=0.01,
    )

    worker.run_forever(stop)

    assert len(store.jobs) == 1
    assert next(iter(store.jobs.values())).status == "succeeded"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"worker_id": ""}, ValueError),
        ({"lease_seconds": 2}, ValueError),
        ({"retry_delay_seconds": -1}, ValueError),
        ({"poll_interval_seconds": 0}, ValueError),
        ({"handlers": {}}, ValueError),
    ],
)
def test_worker_rejects_invalid_configuration(
    kwargs: dict[str, object], error: type[Exception]
) -> None:
    values: dict[str, object] = {
        "store": FakeJobStore(),
        "handlers": {"self.check": lambda _: {}},
        "worker_id": "worker-a",
    }
    values.update(kwargs)
    with pytest.raises(error):
        Worker(**values)  # type: ignore[arg-type]
