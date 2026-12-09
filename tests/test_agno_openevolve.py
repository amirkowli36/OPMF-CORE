from __future__ import annotations

import importlib.util
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from opmf.integrations.agno_openevolve import create_openevolve_toolkit
from opmf.integrations.openevolve import OpenEvolveRunResult
from opmf.memory.audit import AuditEvent

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("agno") is None,
    reason="Agno runtime extra is not installed",
)


class FakeOpenEvolveClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def run(self, **kwargs: Any) -> OpenEvolveRunResult:
        self.calls.append(kwargs)
        return OpenEvolveRunResult(
            run_id=kwargs["run_id"],
            best_score=0.93,
            metrics={"combined_score": 0.93, "runtime": 0.12},
            best_code_path=f"/workspace/openevolve-runs/{kwargs['run_id']}/best_candidate.py",
            best_code_sha256="a" * 64,
            output_dir=f"/workspace/openevolve-runs/{kwargs['run_id']}",
        )


class FakeOpenEvolveRunStore:
    def __init__(self) -> None:
        self.results: dict[str, dict[str, Any]] = {}

    def save(self, result: OpenEvolveRunResult) -> str:
        if result.run_id in self.results:
            raise FileExistsError(result.run_id)
        payload = {
            "schema_version": 1,
            "run_id": result.run_id,
            "best_score": result.best_score,
            "metrics": dict(result.metrics),
            "best_code_path": result.best_code_path,
            "best_code_sha256": result.best_code_sha256,
            "output_dir": result.output_dir,
        }
        self.results[result.run_id] = payload
        return result.run_id

    def get(self, run_id: str) -> dict[str, Any] | None:
        return self.results.get(run_id)


class FakeAuditStore:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> str:
        self.events.append(event)
        return event.event_id


def make_toolkit(
    client: FakeOpenEvolveClient | None = None,
    run_store: FakeOpenEvolveRunStore | None = None,
    audit_store: FakeAuditStore | None = None,
) -> tuple[Any, FakeOpenEvolveClient, FakeOpenEvolveRunStore, FakeAuditStore]:
    selected_client = client or FakeOpenEvolveClient()
    selected_store = run_store or FakeOpenEvolveRunStore()
    selected_audit = audit_store or FakeAuditStore()
    toolkit = create_openevolve_toolkit(
        selected_client,  # type: ignore[arg-type]
        initial_program="initial.py",
        evaluation_bundle="evaluation",
        evaluator_file="evaluator.py",
        config_file="configs/openevolve.yaml",
        iterations=25,
        target_score=0.95,
        output_parent="openevolve-runs",
        run_store=selected_store,  # type: ignore[arg-type]
        audit_store=selected_audit,  # type: ignore[arg-type]
        actor_id="ci-evolution-agent",
    )
    return toolkit, selected_client, selected_store, selected_audit


def test_openevolve_toolkit_exposes_only_fixed_run_and_show_tools() -> None:
    toolkit, client, store, audit = make_toolkit()

    assert toolkit.name == "opmf_openevolve"
    assert set(toolkit.get_functions()) == {
        "run_code_evolution",
        "show_code_evolution",
    }

    result = toolkit.run_code_evolution("opmf-evo-001")

    assert result == {
        "run_id": "opmf-evo-001",
        "best_score": 0.93,
        "metrics": {"combined_score": 0.93, "runtime": 0.12},
        "best_code_path": "/workspace/openevolve-runs/opmf-evo-001/best_candidate.py",
        "best_code_sha256": "a" * 64,
        "output_dir": "/workspace/openevolve-runs/opmf-evo-001",
    }
    assert client.calls == [
        {
            "initial_program": "initial.py",
            "evaluation_bundle": "evaluation",
            "evaluator_file": "evaluator.py",
            "config_file": "configs/openevolve.yaml",
            "iterations": 25,
            "run_id": "opmf-evo-001",
            "target_score": 0.95,
            "output_parent": "openevolve-runs",
            "max_bundle_bytes": 100_000_000,
            "max_bundle_files": 2_000,
            "max_candidate_bytes": 2_000_000,
        }
    ]
    assert [event.operation for event in audit.events] == [
        "openevolve.run",
        "openevolve.run",
    ]
    assert [event.status for event in audit.events] == ["started", "succeeded"]
    assert audit.events[0].experiment_id == "opmf-evo-001"
    assert audit.events[1].metadata["best_code_sha256"] == "a" * 64
    assert store.get("opmf-evo-001") == {
        "schema_version": 1,
        **result,
    }


def test_show_reads_persisted_result_without_rerunning_engine() -> None:
    toolkit, client, store, audit = make_toolkit()
    original = toolkit.run_code_evolution("opmf-evo-002")

    shown = toolkit.show_code_evolution("opmf-evo-002")

    assert shown == {"run_id": "opmf-evo-002", "found": True, **store.get("opmf-evo-002")}
    assert len(client.calls) == 1
    assert audit.events[-2].operation == "openevolve.show"
    assert [event.status for event in audit.events[-2:]] == ["started", "succeeded"]
    assert original["best_score"] == shown["best_score"]


def test_duplicate_run_id_is_rejected_before_starting_a_new_evolution() -> None:
    toolkit, client, _, audit = make_toolkit()
    toolkit.run_code_evolution("opmf-evo-003")

    with pytest.raises(FileExistsError, match="already exists"):
        toolkit.run_code_evolution("opmf-evo-003")

    assert len(client.calls) == 1
    assert len(audit.events) == 2


def test_invalid_run_id_is_rejected_before_engine_or_audit_calls() -> None:
    toolkit, client, _, audit = make_toolkit()

    with pytest.raises(ValueError, match="run_id"):
        toolkit.run_code_evolution("../escape")

    assert client.calls == []
    assert audit.events == []


def test_audit_start_failure_prevents_open_evolve_execution() -> None:
    client = FakeOpenEvolveClient()

    class BrokenAuditStore:
        def record(self, event: AuditEvent) -> str:
            raise OSError("audit database unavailable")

    toolkit = create_openevolve_toolkit(
        client,  # type: ignore[arg-type]
        initial_program="initial.py",
        evaluation_bundle="evaluation",
        evaluator_file="evaluator.py",
        config_file="configs/openevolve.yaml",
        iterations=10,
        run_store=FakeOpenEvolveRunStore(),  # type: ignore[arg-type]
        audit_store=BrokenAuditStore(),  # type: ignore[arg-type]
    )

    with pytest.raises(OSError, match="audit database unavailable"):
        toolkit.run_code_evolution("opmf-evo-004")

    assert client.calls == []


def test_run_store_failure_is_audited_and_not_reported_as_success() -> None:
    client = FakeOpenEvolveClient()

    class BrokenRunStore:
        def get(self, run_id: str) -> None:
            return None

        def save(self, result: OpenEvolveRunResult) -> str:
            raise OSError("PostgreSQL write failed")

    audit = FakeAuditStore()
    toolkit = create_openevolve_toolkit(
        client,  # type: ignore[arg-type]
        initial_program="initial.py",
        evaluation_bundle="evaluation",
        evaluator_file="evaluator.py",
        config_file="configs/openevolve.yaml",
        iterations=10,
        run_store=BrokenRunStore(),  # type: ignore[arg-type]
        audit_store=audit,  # type: ignore[arg-type]
    )

    with pytest.raises(OSError, match="PostgreSQL write failed"):
        toolkit.run_code_evolution("opmf-evo-005")

    assert len(client.calls) == 1
    assert [event.status for event in audit.events] == ["started", "failed"]
    assert audit.events[-1].error_type == "OSError"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"iterations": 0}, ValueError),
        ({"iterations": 1_001}, ValueError),
        ({"iterations": True}, TypeError),
        ({"actor_id": ""}, ValueError),
        ({"max_bundle_files": 0}, ValueError),
    ],
)
def test_factory_rejects_unbounded_or_invalid_configuration(
    kwargs: dict[str, object],
    error: type[Exception],
) -> None:
    values: dict[str, Any] = {
        "initial_program": "initial.py",
        "evaluation_bundle": "evaluation",
        "evaluator_file": "evaluator.py",
        "config_file": "configs/openevolve.yaml",
        "iterations": 10,
        "run_store": FakeOpenEvolveRunStore(),
        "audit_store": FakeAuditStore(),
    }
    values.update(kwargs)
    with pytest.raises(error):
        create_openevolve_toolkit(FakeOpenEvolveClient(), **values)  # type: ignore[arg-type]


def test_openevolve_toolkit_is_agentos_compatible(tmp_path: Path) -> None:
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

    toolkit, _, _, _ = make_toolkit()
    database = SqliteDb(db_file=str(tmp_path / "agno-openevolve.db"))
    agent = Agent(
        name="OPMF OpenEvolve test",
        model=NoCallModel(id="opmf-openevolve-no-call"),
        tools=[toolkit],
        db=database,
    )
    runtime = AgentOS(agents=[agent], db=database, scheduler=False, mcp=False)

    assert runtime.get_app() is not None
    assert set(toolkit.get_functions()) == {
        "run_code_evolution",
        "show_code_evolution",
    }
