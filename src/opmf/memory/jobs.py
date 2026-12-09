"""Durable job contracts shared by OPMF job stores and workers."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Protocol

_JOB_TYPE = re.compile(r"^[a-z][a-z0-9_.-]{0,79}$")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")
_JOB_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f-]{27,35}$")
MAX_DOCUMENT_BYTES = 65_536


class IdempotencyConflictError(ValueError):
    """An idempotency key was reused for a different request."""


class JobNotFoundError(LookupError):
    """A requested job does not exist."""


class LeaseLostError(RuntimeError):
    """A worker no longer owns the job lease."""


def validate_job_type(value: str) -> str:
    if not isinstance(value, str) or not _JOB_TYPE.fullmatch(value):
        raise ValueError("job_type must be a lowercase identifier of at most 80 characters")
    return value


def validate_idempotency_key(value: str) -> str:
    if not isinstance(value, str) or not _IDEMPOTENCY_KEY.fullmatch(value):
        raise ValueError("idempotency_key must be 1-160 safe ASCII characters")
    return value


def validate_job_id(value: str) -> str:
    if not isinstance(value, str) or not _JOB_ID.fullmatch(value):
        raise ValueError("job_id must be a UUID")
    return value


def normalize_json_mapping(
    value: Mapping[str, Any],
    *,
    label: str,
    max_bytes: int = MAX_DOCUMENT_BYTES,
) -> dict[str, Any]:
    """Return a JSON-safe copy, rejecting non-finite numbers and oversized data."""
    if not isinstance(value, Mapping):
        raise TypeError(f"{label} must be a mapping")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{label} keys must be strings")
    try:
        encoded = json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must contain JSON-safe values") from exc
    if len(encoded) > max_bytes:
        raise ValueError(f"{label} exceeds the {max_bytes}-byte limit")
    decoded = json.loads(encoded)
    if not isinstance(decoded, dict):
        raise TypeError(f"{label} must encode as a JSON object")
    return decoded


@dataclass(frozen=True, slots=True)
class Job:
    """Immutable snapshot of one durable OPMF job."""

    job_id: str
    job_type: str
    idempotency_key: str
    payload: Mapping[str, Any]
    status: str
    attempts: int
    max_attempts: int
    created_at: datetime
    updated_at: datetime
    available_at: datetime
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    result: Mapping[str, Any] | None = None
    last_error_type: str | None = None

    def __post_init__(self) -> None:
        validate_job_id(self.job_id)
        validate_job_type(self.job_type)
        validate_idempotency_key(self.idempotency_key)
        if self.status not in {"queued", "running", "succeeded", "failed"}:
            raise ValueError("unsupported job status")
        if not 0 <= self.attempts <= self.max_attempts <= 10:
            raise ValueError("invalid job attempt counters")
        for name in ("created_at", "updated_at", "available_at"):
            value = getattr(self, name)
            if not isinstance(value, datetime) or value.tzinfo is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.lease_expires_at is not None and self.lease_expires_at.tzinfo is None:
            raise ValueError("lease_expires_at must be timezone-aware")
        object.__setattr__(
            self,
            "payload",
            MappingProxyType(normalize_json_mapping(self.payload, label="payload")),
        )
        if self.result is not None:
            object.__setattr__(
                self,
                "result",
                MappingProxyType(normalize_json_mapping(self.result, label="result")),
            )


class JobStore(Protocol):
    """Storage contract for enqueueing, claiming, and completing durable jobs."""

    def enqueue(
        self,
        job_type: str,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str,
        max_attempts: int = 3,
        available_at: datetime | None = None,
    ) -> Job:
        """Insert a job or return the matching existing idempotent request."""
        ...

    def claim_next(self, worker_id: str, *, lease_seconds: int) -> Job | None:
        """Atomically claim the next available or expired-lease job."""
        ...

    def renew_lease(
        self, job_id: str, worker_id: str, *, lease_seconds: int
    ) -> bool:
        """Extend a running job lease owned by this worker."""
        ...

    def complete(
        self, job_id: str, worker_id: str, result: Mapping[str, Any]
    ) -> None:
        """Mark an owned job as successfully completed."""
        ...

    def fail(
        self,
        job_id: str,
        worker_id: str,
        *,
        error_type: str,
        retry_delay_seconds: int,
    ) -> str:
        """Record a failure and return queued or failed."""
        ...

    def get(self, job_id: str) -> Job | None:
        """Return a persisted job snapshot."""
        ...
