"""Typed, append-only audit event contract shared by OPMF integrations."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Protocol
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """One lifecycle event; payloads must not contain credentials or raw output."""

    operation: str
    status: str
    experiment_id: str | None = None
    actor: str = "opmf"
    duration_ms: int = 0
    error_type: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid4()))
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not isinstance(self.operation, str) or not self.operation.strip():
            raise ValueError("operation must be a non-empty string")
        if not isinstance(self.status, str) or self.status not in {
            "started", "succeeded", "failed", "timed_out"
        }:
            raise ValueError("unsupported audit event status")
        if not isinstance(self.actor, str) or not self.actor.strip():
            raise ValueError("actor must be a non-empty string")
        if self.experiment_id is not None and not isinstance(self.experiment_id, str):
            raise TypeError("experiment_id must be a string or None")
        if isinstance(self.duration_ms, bool) or not isinstance(self.duration_ms, int):
            raise TypeError("duration_ms must be an integer")
        if self.duration_ms < 0:
            raise ValueError("duration_ms cannot be negative")
        if self.error_type is not None and not isinstance(self.error_type, str):
            raise TypeError("error_type must be a string or None")
        if not isinstance(self.event_id, str) or not self.event_id.strip():
            raise ValueError("event_id must be a non-empty string")
        if not isinstance(self.occurred_at, datetime) or self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must be a timezone-aware datetime")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")

        metadata = dict(self.metadata)
        if any(not isinstance(key, str) for key in metadata):
            raise TypeError("metadata keys must be strings")
        json.dumps(metadata, allow_nan=False, sort_keys=True)
        object.__setattr__(self, "metadata", MappingProxyType(metadata))
        object.__setattr__(self, "occurred_at", self.occurred_at.astimezone(timezone.utc))


class AuditStore(Protocol):
    """Storage interface used by integrations that emit audit events."""

    def record(self, event: AuditEvent) -> str:
        """Append one event and return its stable event identifier."""
        ...
