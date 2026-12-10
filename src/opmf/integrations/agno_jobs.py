"""Agno Toolkit for submitting and inspecting allowlisted OPMF jobs."""

from __future__ import annotations

from collections.abc import Mapping
from time import monotonic_ns
from typing import Any
from uuid import UUID, uuid4

from opmf.memory.audit import AuditEvent, AuditStore
from opmf.memory.jobs import JobStore, validate_job_type


def create_job_toolkit(
    store: JobStore,
    *,
    allowed_job_types: set[str] | frozenset[str],
    max_attempts: int = 3,
    max_attempts_by_type: Mapping[str, int] | None = None,
    audit_store: AuditStore | None = None,
    actor_id: str = "opmf-agent",
) -> Any:
    """Expose durable job intake without exposing shell, filesystem, or Git tools."""
    if not isinstance(allowed_job_types, (set, frozenset)) or not allowed_job_types:
        raise ValueError("allowed_job_types must be a non-empty set")
    allowed = frozenset(validate_job_type(item) for item in allowed_job_types)
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
        raise TypeError("max_attempts must be an integer")
    if not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts must be between 1 and 10")
    if max_attempts_by_type is None:
        attempts_by_type: dict[str, int] = {}
    else:
        if not isinstance(max_attempts_by_type, Mapping):
            raise TypeError("max_attempts_by_type must be a mapping")
        attempts_by_type = {}
        for job_type, attempts in max_attempts_by_type.items():
            checked_type = validate_job_type(job_type)
            if checked_type not in allowed:
                raise ValueError(
                    f"attempt limit configured for a job type that is not allowlisted: {checked_type}"
                )
            if isinstance(attempts, bool) or not isinstance(attempts, int):
                raise TypeError("per-type max_attempts values must be integers")
            if not 1 <= attempts <= 10:
                raise ValueError("per-type max_attempts values must be between 1 and 10")
            attempts_by_type[checked_type] = attempts
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise ValueError("actor_id must be a non-empty string")

    try:
        from agno.tools import Toolkit
    except ImportError as exc:
        raise RuntimeError(
            "Agno Toolkit is unavailable; install opmf-core[runtime]."
        ) from exc

    class OPMFJobToolkit(Toolkit):
        def __init__(self) -> None:
            self._store = store
            self._allowed = allowed
            self._max_attempts = max_attempts
            self._attempts_by_type = attempts_by_type
            self._audit_store = audit_store
            self._actor_id = actor_id
            super().__init__(
                name="opmf_jobs",
                tools=[self.submit_job, self.show_job],
                instructions=(
                    "Submit jobs only for explicitly requested or approved work. "
                    "The host allowlist determines available job types. Use a "
                    "stable idempotency key for each logical request. Never put "
                    "API keys, passwords, tokens, or other secrets in job payloads; "
                    "pass secret references managed by the host instead. A queued "
                    "job is not completed work: inspect it with show_job. The "
                    "worker only executes host-registered handlers."
                ),
            )

        def _audit_start(self, operation: str, job_id: str | None) -> int | None:
            if self._audit_store is None:
                return None
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status="started",
                    experiment_id=job_id,
                    actor=self._actor_id,
                )
            )
            return monotonic_ns()

        def _audit_finish(
            self,
            operation: str,
            job_id: str | None,
            started_at: int | None,
            *,
            status: str,
            error_type: str | None = None,
        ) -> None:
            if self._audit_store is None or started_at is None:
                return
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status=status,
                    experiment_id=job_id,
                    actor=self._actor_id,
                    duration_ms=max(0, (monotonic_ns() - started_at) // 1_000_000),
                    error_type=error_type,
                )
            )

        @staticmethod
        def _document(job: Any) -> dict[str, Any]:
            return {
                "job_id": job.job_id,
                "job_type": job.job_type,
                "status": job.status,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "available_at": job.available_at.isoformat(),
                "last_error_type": job.last_error_type,
                "result": dict(job.result) if job.result is not None else None,
            }

        def submit_job(
            self,
            job_type: str,
            payload: dict[str, Any],
            idempotency_key: str,
        ) -> dict[str, Any]:
            """Queue one allowlisted job with a stable idempotency key."""
            checked_type = validate_job_type(job_type)
            if checked_type not in self._allowed:
                raise ValueError(f"Job type is not enabled: {checked_type}")
            started_at = self._audit_start("job.enqueue", None)
            try:
                job = self._store.enqueue(
                    checked_type,
                    payload,
                    idempotency_key=idempotency_key,
                    max_attempts=self._attempts_by_type.get(
                        checked_type, self._max_attempts
                    ),
                )
            except Exception as exc:
                self._audit_finish(
                    "job.enqueue",
                    None,
                    started_at,
                    status="failed",
                    error_type=type(exc).__name__,
                )
                raise
            self._audit_finish(
                "job.enqueue",
                job.job_id,
                started_at,
                status="succeeded",
            )
            return self._document(job)

        def show_job(self, job_id: str) -> dict[str, Any]:
            """Read the current state of a queued, running, or completed job."""
            started_at = self._audit_start("job.show", job_id)
            try:
                job = self._store.get(job_id)
            except Exception as exc:
                self._audit_finish(
                    "job.show",
                    job_id,
                    started_at,
                    status="failed",
                    error_type=type(exc).__name__,
                )
                raise
            if job is None:
                self._audit_finish(
                    "job.show",
                    job_id,
                    started_at,
                    status="failed",
                    error_type="JobNotFound",
                )
                return {"job_id": job_id, "found": False}
            self._audit_finish(
                "job.show",
                job_id,
                started_at,
                status="succeeded",
            )
            return {"found": True, **self._document(job)}

    return OPMFJobToolkit()



def create_product_request_toolkit(
    store: JobStore,
    *,
    max_attempts: int = 3,
    audit_store: AuditStore | None = None,
    actor_id: str = "opmf-agent",
) -> Any:
    """Expose one natural-language product request tool to an Agno agent.

    The tool always queues the same host-owned job type. Product-vs-discovery
    routing, provider selection, and credentials remain worker/host concerns.
    """
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
        raise TypeError("max_attempts must be an integer")
    if not 1 <= max_attempts <= 3:
        raise ValueError("max_attempts must be between 1 and 3")
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise ValueError("actor_id must be a non-empty string")

    try:
        from agno.tools import Toolkit
    except ImportError as exc:
        raise RuntimeError(
            "Agno Toolkit is unavailable; install opmf-core[runtime]."
        ) from exc

    class OPMFProductRequestToolkit(Toolkit):
        def __init__(self) -> None:
            self._store = store
            self._max_attempts = max_attempts
            self._audit_store = audit_store
            self._actor_id = actor_id
            super().__init__(
                name="opmf_product_requests",
                tools=[self.request_product, self.show_job],
                instructions=(
                    "Use request_product for any product the user asks OPMF to "
                    "create. Submit the user's natural-language request without "
                    "choosing a product type or resource category. OPMF routes "
                    "registered products to their standard capability bundle and "
                    "unknown product types to configured resource discovery. "
                    "A queued job is not a completed result; use show_job to inspect "
                    "its status. Never put API keys, passwords, or tokens in a "
                    "request. Provider credentials are managed by the host."
                ),
            )

        def _audit_start(self, operation: str, job_id: str | None) -> int | None:
            if self._audit_store is None:
                return None
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status="started",
                    experiment_id=job_id,
                    actor=self._actor_id,
                )
            )
            return monotonic_ns()

        def _audit_finish(
            self,
            operation: str,
            job_id: str | None,
            started_at: int | None,
            *,
            status: str,
            error_type: str | None = None,
        ) -> None:
            if self._audit_store is None or started_at is None:
                return
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status=status,
                    experiment_id=job_id,
                    actor=self._actor_id,
                    duration_ms=max(0, (monotonic_ns() - started_at) // 1_000_000),
                    error_type=error_type,
                )
            )

        @staticmethod
        def _document(job: Any) -> dict[str, Any]:
            return {
                "job_id": job.job_id,
                "job_type": job.job_type,
                "status": job.status,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "available_at": job.available_at.isoformat(),
                "last_error_type": job.last_error_type,
                "result": dict(job.result) if job.result is not None else None,
            }

        def request_product(
            self,
            request_text: str,
            request_id: str | None = None,
        ) -> dict[str, Any]:
            """Queue one natural-language request for product creation or discovery."""
            if (
                not isinstance(request_text, str)
                or not request_text.strip()
                or len(request_text) > 400
                or any(ord(char) < 32 for char in request_text)
            ):
                raise ValueError(
                    "request_text must contain 1-400 printable characters"
                )
            stable_id = request_id if request_id is not None else str(uuid4())
            try:
                canonical_id = str(UUID(stable_id))
            except (ValueError, TypeError, AttributeError):
                raise ValueError("request_id must be a canonical UUID") from None
            if canonical_id != stable_id:
                raise ValueError("request_id must use canonical UUID formatting")

            idempotency_key = f"customer-autonomous-request:{stable_id}"
            payload = {
                "request_id": stable_id,
                "request_text": request_text,
            }
            started_at = self._audit_start("customer.request.enqueue", None)
            try:
                job = self._store.enqueue(
                    "customer.autonomous_request",
                    payload,
                    idempotency_key=idempotency_key,
                    max_attempts=self._max_attempts,
                )
            except Exception as exc:  # noqa: BLE001 - record safe failure type
                self._audit_finish(
                    "customer.request.enqueue",
                    None,
                    started_at,
                    status="failed",
                    error_type=type(exc).__name__,
                )
                raise
            self._audit_finish(
                "customer.request.enqueue",
                job.job_id,
                started_at,
                status="succeeded",
            )
            return {
                "request_id": stable_id,
                "route": "automatic",
                "job": self._document(job),
            }

        def show_job(self, job_id: str) -> dict[str, Any]:
            """Inspect a queued autonomous product request."""
            started_at = self._audit_start("customer.request.show", job_id)
            try:
                job = self._store.get(job_id)
            except Exception as exc:  # noqa: BLE001 - record safe failure type
                self._audit_finish(
                    "customer.request.show",
                    job_id,
                    started_at,
                    status="failed",
                    error_type=type(exc).__name__,
                )
                raise
            if job is None:
                self._audit_finish(
                    "customer.request.show",
                    job_id,
                    started_at,
                    status="failed",
                    error_type="JobNotFound",
                )
                return {"job_id": job_id, "found": False}
            if job.job_type != "customer.autonomous_request":
                self._audit_finish(
                    "customer.request.show",
                    job_id,
                    started_at,
                    status="failed",
                    error_type="WrongJobType",
                )
                return {
                    "job_id": job_id,
                    "found": False,
                    "reason": "not_an_autonomous_product_request",
                }
            self._audit_finish(
                "customer.request.show",
                job_id,
                started_at,
                status="succeeded",
            )
            return {"found": True, **self._document(job)}

    return OPMFProductRequestToolkit()
