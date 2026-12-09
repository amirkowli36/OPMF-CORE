"""Lease-based durable job worker for OPMF."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import Event, Thread
from typing import Any

from opmf.memory.jobs import (
    Job,
    JobStore,
    LeaseLostError,
    normalize_json_mapping,
    validate_job_type,
)

JobHandler = Callable[[Job], Mapping[str, Any]]
_WORKER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@dataclass(frozen=True, slots=True)
class JobOutcome:
    job_id: str
    status: str
    attempts: int
    error_type: str | None = None


class Worker:
    """Execute only host-registered handlers using PostgreSQL-backed leases.

    Delivery is at-least-once: handlers must be idempotent because a process can
    stop after an external side effect but before the completion write commits.
    """

    def __init__(
        self,
        store: JobStore,
        handlers: Mapping[str, JobHandler],
        *,
        worker_id: str,
        lease_seconds: int = 300,
        retry_delay_seconds: int = 30,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        if not isinstance(worker_id, str) or not _WORKER_ID.fullmatch(worker_id):
            raise ValueError("worker_id must be 1-128 safe characters")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int):
            raise TypeError("lease_seconds must be an integer")
        if not 3 <= lease_seconds <= 86_400:
            raise ValueError("lease_seconds must be between 3 and 86400")
        if isinstance(retry_delay_seconds, bool) or not isinstance(
            retry_delay_seconds, int
        ):
            raise TypeError("retry_delay_seconds must be an integer")
        if not 0 <= retry_delay_seconds <= 86_400:
            raise ValueError("retry_delay_seconds must be between 0 and 86400")
        if (
            isinstance(poll_interval_seconds, bool)
            or not isinstance(poll_interval_seconds, (int, float))
            or poll_interval_seconds <= 0
        ):
            raise ValueError("poll_interval_seconds must be positive")
        if not isinstance(handlers, Mapping) or not handlers:
            raise ValueError("handlers must be a non-empty mapping")
        checked_handlers: dict[str, JobHandler] = {}
        for job_type, handler in handlers.items():
            checked_type = validate_job_type(job_type)
            if not callable(handler):
                raise TypeError(f"handler for {checked_type} must be callable")
            checked_handlers[checked_type] = handler

        self.store = store
        self.handlers = checked_handlers
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds
        self.retry_delay_seconds = retry_delay_seconds
        self.poll_interval_seconds = float(poll_interval_seconds)

    def run_once(self) -> JobOutcome | None:
        """Claim and execute one job; return None when the queue is empty."""
        job = self.store.claim_next(
            self.worker_id,
            lease_seconds=self.lease_seconds,
        )
        if job is None:
            return None

        stop_heartbeat = Event()
        lease_lost = Event()
        heartbeat = Thread(
            target=self._heartbeat,
            args=(job, stop_heartbeat, lease_lost),
            name=f"opmf-lease-{job.job_id[:8]}",
            daemon=True,
        )
        heartbeat.start()
        try:
            handler = self.handlers.get(job.job_type)
            if handler is None:
                raise LookupError(f"No handler registered for job type {job.job_type}")
            result = handler(job)
            normalized_result = normalize_json_mapping(result, label="job result")
        # Any handler failure must be converted into a bounded durable retry.
        except Exception as exc:  # noqa: BLE001
            stop_heartbeat.set()
            heartbeat.join(timeout=2)
            if lease_lost.is_set():
                return JobOutcome(
                    job_id=job.job_id,
                    status="lease_lost",
                    attempts=job.attempts,
                    error_type=type(exc).__name__,
                )
            try:
                status = self.store.fail(
                    job.job_id,
                    self.worker_id,
                    error_type=type(exc).__name__,
                    retry_delay_seconds=self.retry_delay_seconds,
                )
            except LeaseLostError:
                return JobOutcome(
                    job_id=job.job_id,
                    status="lease_lost",
                    attempts=job.attempts,
                    error_type=type(exc).__name__,
                )
            return JobOutcome(
                job_id=job.job_id,
                status=status,
                attempts=job.attempts,
                error_type=type(exc).__name__,
            )

        stop_heartbeat.set()
        heartbeat.join(timeout=2)
        if lease_lost.is_set():
            return JobOutcome(
                job_id=job.job_id,
                status="lease_lost",
                attempts=job.attempts,
            )
        try:
            self.store.complete(job.job_id, self.worker_id, normalized_result)
        except LeaseLostError:
            return JobOutcome(
                job_id=job.job_id,
                status="lease_lost",
                attempts=job.attempts,
            )
        return JobOutcome(
            job_id=job.job_id,
            status="succeeded",
            attempts=job.attempts,
        )

    def run_forever(self, stop_event: Event) -> None:
        """Poll until stop_event is set; process supervisors should restart crashes."""
        if not isinstance(stop_event, Event):
            raise TypeError("stop_event must be a threading.Event")
        while not stop_event.is_set():
            outcome = self.run_once()
            if outcome is None:
                stop_event.wait(self.poll_interval_seconds)

    def _heartbeat(self, job: Job, stop: Event, lease_lost: Event) -> None:
        interval = max(1.0, self.lease_seconds / 3)
        while not stop.wait(interval):
            try:
                renewed = self.store.renew_lease(
                    job.job_id,
                    self.worker_id,
                    lease_seconds=self.lease_seconds,
                )
            # A store outage means this worker cannot prove it still owns the lease.
            except Exception:  # noqa: BLE001
                lease_lost.set()
                return
            if not renewed:
                lease_lost.set()
                return
