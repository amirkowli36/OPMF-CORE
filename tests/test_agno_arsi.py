from __future__ import annotations

import importlib.util
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from opmf.integrations.agno_arsi import create_arsi_toolkit
from opmf.memory.audit import AuditEvent

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("agno") is None,
    reason="Agno runtime extra is not installed",
)


class FakeArsiClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def doctor(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(("doctor", (), kwargs))
        return SimpleNamespace(payload={"recipeId": "demo", "checks": []})

    def run(self, experiment_id: str, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(("run", (experiment_id,), kwargs))
        return SimpleNamespace(
            status="succeeded",
            payload={"id": experiment_id, "status": "succeeded"},
        )

    def show(self, experiment_id: str, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(("show", (experiment_id,), kwargs))
        return SimpleNamespace(
            payload={"id": experiment_id, "status": "succeeded"}
        )


class FakeAuditStore:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> str:
        self.events.append(event)
        return event.event_id


def test_arsi_toolkit_registers_only_bounded_operations() -> None:
    client = FakeArsiClient()
    toolkit = create_arsi_toolkit(
        client,  # type: ignore[arg-type]
        max_run_seconds=700,
        doctor_timeout_seconds=90,
        show_timeout_seconds=30,
    )

    assert toolkit.name == "opmf_arsi"
    assert set(toolkit.get_functions()) == {
        "doctor_recipe",
        "run_experiment",
        "show_experiment",
    }
    assert toolkit.doctor_recipe() == {"recipeId": "demo", "checks": []}
    assert toolkit.run_experiment("opmf-test-1") == {
        "experiment_id": "opmf-test-1",
        "status": "succeeded",
        "result": {"id": "opmf-test-1", "status": "succeeded"},
    }
    assert toolkit.show_experiment("opmf-test-1") == {
        "id": "opmf-test-1",
        "status": "succeeded",
    }
    assert client.calls == [
        ("doctor", (), {"timeout_seconds": 90}),
        ("run", ("opmf-test-1",), {"timeout_seconds": 700}),
        ("show", ("opmf-test-1",), {"timeout_seconds": 30}),
    ]


def test_arsi_toolkit_audits_operation_start_and_completion() -> None:
    client = FakeArsiClient()
    audit = FakeAuditStore()
    toolkit = create_arsi_toolkit(
        client,  # type: ignore[arg-type]
        audit_store=audit,  # type: ignore[arg-type]
        actor_id="ci-agent",
    )

    toolkit.doctor_recipe()
    toolkit.run_experiment("audited-run")
    toolkit.show_experiment("audited-run")

    assert [event.operation for event in audit.events] == [
        "doctor", "doctor", "run", "run", "show", "show"
    ]
    assert [event.status for event in audit.events] == [
        "started", "succeeded", "started", "succeeded", "started", "succeeded"
    ]
    assert all(event.actor == "ci-agent" for event in audit.events)
    assert audit.events[2].experiment_id == "audited-run"
    assert audit.events[3].metadata == {"result_status": "succeeded"}


def test_audit_start_failure_prevents_arsi_execution() -> None:
    client = FakeArsiClient()

    class BrokenAuditStore:
        def record(self, event: AuditEvent) -> str:
            raise OSError("audit database unavailable")

    toolkit = create_arsi_toolkit(
        client,  # type: ignore[arg-type]
        audit_store=BrokenAuditStore(),  # type: ignore[arg-type]
    )
    with pytest.raises(OSError, match="audit database unavailable"):
        toolkit.run_experiment("must-not-run")

    assert client.calls == []


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"max_run_seconds": 0}, ValueError),
        ({"max_run_seconds": 86_401}, ValueError),
        ({"doctor_timeout_seconds": True}, TypeError),
        ({"show_timeout_seconds": 0}, ValueError),
        ({"actor_id": ""}, ValueError),
    ],
)
def test_arsi_toolkit_rejects_unbounded_configuration(
    kwargs: dict[str, object], error: type[Exception]
) -> None:
    with pytest.raises(error):
        create_arsi_toolkit(FakeArsiClient(), **kwargs)  # type: ignore[arg-type]


def test_arsi_toolkit_is_an_agentos_compatible_toolkit(
    tmp_path: Path,
) -> None:
    from agno.agent import Agent
    from agno.db.sqlite import SqliteDb
    from agno.models.base import Model
    from agno.models.response import ModelResponse
    from agno.os import AgentOS

    class NoCallModel(Model):
        def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
            raise AssertionError("The smoke test must not call a model")

        async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
            raise AssertionError("The smoke test must not call a model")

        def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
            raise AssertionError("The smoke test must not call a model")
            yield ModelResponse()

        async def ainvoke_stream(
            self, *args: Any, **kwargs: Any
        ) -> AsyncIterator[ModelResponse]:
            raise AssertionError("The smoke test must not call a model")
            yield ModelResponse()

        def _parse_provider_response(
            self, response: Any, **kwargs: Any
        ) -> ModelResponse:
            raise AssertionError("The smoke test must not call a model")

        def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
            raise AssertionError("The smoke test must not call a model")

    toolkit = create_arsi_toolkit(FakeArsiClient())  # type: ignore[arg-type]
    database = SqliteDb(db_file=str(tmp_path / "agentos.db"))
    agent = Agent(
        name="OPMF ARSI bridge test",
        model=NoCallModel(id="opmf-no-call-test"),
        tools=[toolkit],
        db=database,
    )
    runtime = AgentOS(agents=[agent], db=database, scheduler=False, mcp=False)

    assert runtime.get_app() is not None
    assert set(toolkit.get_functions()) == {
        "doctor_recipe",
        "run_experiment",
        "show_experiment",
    }
