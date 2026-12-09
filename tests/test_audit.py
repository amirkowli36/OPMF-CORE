from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from opmf.memory.audit import AuditEvent


def test_audit_event_normalizes_timestamp_and_freezes_metadata() -> None:
    local_time = datetime(
        2026, 12, 9, 12, 0, tzinfo=timezone(timedelta(hours=3))
    )
    event = AuditEvent(
        operation="run",
        status="started",
        experiment_id="exp-1",
        occurred_at=local_time,
        metadata={"recipe": "minimal"},
    )

    assert event.occurred_at.tzinfo == UTC
    assert event.occurred_at.hour == 9
    assert event.metadata == {"recipe": "minimal"}
    with pytest.raises(TypeError):
        event.metadata["recipe"] = "changed"  # type: ignore[index]


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"operation": ""}, ValueError),
        ({"status": "pending"}, ValueError),
        ({"actor": ""}, ValueError),
        ({"duration_ms": -1}, ValueError),
        ({"duration_ms": True}, TypeError),
        ({"metadata": {1: "not-string-key"}}, TypeError),
    ],
)
def test_audit_event_rejects_invalid_fields(
    kwargs: dict[str, object], error: type[Exception]
) -> None:
    values: dict[str, object] = {
        "operation": "run",
        "status": "started",
    }
    values.update(kwargs)
    with pytest.raises(error):
        AuditEvent(**values)  # type: ignore[arg-type]


def test_audit_event_rejects_naive_timestamp() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        AuditEvent(
            operation="run",
            status="started",
            occurred_at=datetime(2026, 12, 9),
        )
