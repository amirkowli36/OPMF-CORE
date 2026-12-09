from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from opmf.integrations.job_handlers import (
    EvolutionEngineReportedFailure,
    JobRecoveryRequiredError,
    create_arsi_run_handler,
    create_openevolve_run_handler,
)
from opmf.integrations.openevolve import OpenEvolveRunResult
from opmf.memory.audit import AuditEvent
from opmf.memory.jobs import Job


class FakeAuditStore:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> str:
        self.events.append(event)
        return event.event_id


class FakeArsiClient:
    def __init__(self, status: str = "succeeded") -> None:
        self.status = status
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def run(self, experiment_id: str, **kwargs: Any) -> Any:
        self.calls.append((experiment_id, kwargs))
        return type(
            "Result",
            (),
            {
                "status": self.status,
                "payload": {"id": experiment_id, "status": self.status},
            },
        )()


class FakeOpenEvolveClient:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.calls: list[dict[str, Any]] = []

    def run(self, **kwargs: Any) -> OpenEvolveRunResult:
        self.calls.append(kwargs)
        output = self.workspace / kwargs["output_parent"] / kwargs["run_id"]
        output.mkdir(parents=True, exist_ok=False)
        return OpenEvolveRunResult(
            run_id=kwargs["run_id"],
            best_score=0.93,
            metrics={"combined_score": 0.93, "runtime": 0.12},
            best_code_path=str(output / "best_candidate.py"),
            best_code_sha256="a" * 64,
            output_dir=str(output),
        )


class FakeOpenEvolveRunStore:
    def __init__(self) -> None:
        self.results: dict[str, dict[str, Any]] = {}
        self.saved: list[str] = []

    def get(self, run_id: str) -> dict[str, Any] | None:
        return self.results.get(run_id)

    def save(self, result: OpenEvolveRunResult) -> str:
        if result.run_id in self.results:
            raise FileExistsError(result.run_id)
        self.results[result.run_id] = {
            "schema_version": 1,
            "run_id": result.run_id,
            "best_score": result.best_score,
            "metrics": dict(result.metrics),
            "best_code_path": result.best_code_path,
            "best_code_sha256": result.best_code_sha256,
            "output_dir": result.output_dir,
        }
        self.saved.append(result.run_id)
        return result.run_id


def make_job(
    job_type: str,
    payload: Mapping[str, Any],
    idempotency_key: str,
    *,
    max_attempts: int = 1,
) -> Job:
    now = datetime.now(UTC)
    return Job(
        job_id=str(uuid4()),
        job_type=job_type,
        idempotency_key=idempotency_key,
        payload=payload,
        status="running",
        attempts=1,
        max_attempts=max_attempts,
        created_at=now,
        updated_at=now,
        available_at=now,
        claimed_by="worker-01",
        lease_expires_at=now,
    )


def test_arsi_handler_runs_fixed_non_resuming_experiment_and_audits() -> None:
    client = FakeArsiClient()
    audit = FakeAuditStore()
    handler = create_arsi_run_handler(
        client,  # type: ignore[arg-type]
        timeout_seconds=321,
        audit_store=audit,  # type: ignore[arg-type]
        actor_id="test-worker",
    )
    job = make_job(
        "arsi.run",
        {"experiment_id": "core-evolution-001"},
        "arsi:core-evolution-001",
    )

    result = handler(job)

    assert result == {
        "experiment_id": "core-evolution-001",
        "engine_status": "succeeded",
        "result": {"id": "core-evolution-001", "status": "succeeded"},
    }
    assert client.calls == [
        (
            "core-evolution-001",
            {"timeout_seconds": 321, "resume": False},
        )
    ]
    assert [event.operation for event in audit.events] == [
        "arsi.worker_run",
        "arsi.worker_run",
    ]
    assert [event.status for event in audit.events] == ["started", "succeeded"]


def test_arsi_handler_marks_engine_reported_failure_as_failed() -> None:
    client = FakeArsiClient(status="failed")
    audit = FakeAuditStore()
    handler = create_arsi_run_handler(
        client,  # type: ignore[arg-type]
        audit_store=audit,  # type: ignore[arg-type]
    )

    with pytest.raises(EvolutionEngineReportedFailure):
        handler(
            make_job(
                "arsi.run",
                {"experiment_id": "core-evolution-002"},
                "arsi:core-evolution-002",
            )
        )

    assert [event.status for event in audit.events] == ["started", "failed"]
    assert audit.events[-1].error_type == "EvolutionEngineReportedFailure"


@pytest.mark.parametrize(
    ("job_type", "payload", "idempotency_key", "max_attempts"),
    [
        ("arsi.run", {"experiment_id": "run-1"}, "wrong-key", 1),
        ("arsi.run", {"experiment_id": "run-1", "extra": True}, "arsi:run-1", 1),
        ("arsi.run", {"experiment_id": "run-1"}, "arsi:run-1", 2),
        ("another.task", {"experiment_id": "run-1"}, "arsi:run-1", 1),
    ],
)
def test_arsi_handler_rejects_non_idempotent_or_unsafe_jobs(
    job_type: str,
    payload: Mapping[str, Any],
    idempotency_key: str,
    max_attempts: int,
) -> None:
    client = FakeArsiClient()
    handler = create_arsi_run_handler(client)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        handler(make_job(job_type, payload, idempotency_key, max_attempts=max_attempts))

    assert client.calls == []


def make_openevolve_handler(
    workspace: Path,
    *,
    client: FakeOpenEvolveClient | None = None,
    store: FakeOpenEvolveRunStore | None = None,
    audit: FakeAuditStore | None = None,
) -> tuple[Any, FakeOpenEvolveClient, FakeOpenEvolveRunStore, FakeAuditStore]:
    selected_client = client or FakeOpenEvolveClient(workspace)
    selected_store = store or FakeOpenEvolveRunStore()
    selected_audit = audit or FakeAuditStore()
    handler = create_openevolve_run_handler(
        selected_client,  # type: ignore[arg-type]
        initial_program="initial.py",
        evaluation_bundle="evaluation",
        evaluator_file="evaluator.py",
        config_file="config.yaml",
        iterations=25,
        run_store=selected_store,  # type: ignore[arg-type]
        audit_store=selected_audit,  # type: ignore[arg-type]
        actor_id="test-worker",
        target_score=0.95,
        output_parent="openevolve-runs",
    )
    return handler, selected_client, selected_store, selected_audit


def test_openevolve_handler_uses_fixed_config_and_persists_result(
    tmp_path: Path,
) -> None:
    handler, client, store, audit = make_openevolve_handler(tmp_path)
    job = make_job(
        "openevolve.run",
        {"run_id": "core-evolution-003"},
        "openevolve:core-evolution-003",
    )

    result = handler(job)

    assert result["run_id"] == "core-evolution-003"
    assert result["best_score"] == 0.93
    assert result["reused_saved_result"] is False
    assert client.calls == [
        {
            "initial_program": "initial.py",
            "evaluation_bundle": "evaluation",
            "evaluator_file": "evaluator.py",
            "config_file": "config.yaml",
            "iterations": 25,
            "run_id": "core-evolution-003",
            "target_score": 0.95,
            "output_parent": "openevolve-runs",
            "max_bundle_bytes": 100_000_000,
            "max_bundle_files": 2_000,
            "max_candidate_bytes": 2_000_000,
        }
    ]
    assert store.saved == ["core-evolution-003"]
    assert [event.status for event in audit.events] == ["started", "succeeded"]


def test_openevolve_handler_reuses_saved_summary_without_rerunning(
    tmp_path: Path,
) -> None:
    workspace = tmp_path
    client = FakeOpenEvolveClient(workspace)
    store = FakeOpenEvolveRunStore()
    store.results["core-evolution-004"] = {
        "schema_version": 1,
        "run_id": "core-evolution-004",
        "best_score": 0.91,
        "metrics": {"score": 0.91},
        "best_code_path": "openevolve-runs/core-evolution-004/best_candidate.py",
        "best_code_sha256": "b" * 64,
        "output_dir": "openevolve-runs/core-evolution-004",
    }
    handler, _, _, audit = make_openevolve_handler(
        workspace, client=client, store=store
    )

    result = handler(
        make_job(
            "openevolve.run",
            {"run_id": "core-evolution-004"},
            "openevolve:core-evolution-004",
        )
    )

    assert result["reused_saved_result"] is True
    assert result["best_score"] == 0.91
    assert client.calls == []
    assert [event.status for event in audit.events] == ["started", "succeeded"]


def test_openevolve_handler_refuses_partial_output_without_summary(
    tmp_path: Path,
) -> None:
    client = FakeOpenEvolveClient(tmp_path)
    partial = tmp_path / "openevolve-runs" / "core-evolution-005"
    partial.mkdir(parents=True)
    handler, _, _, audit = make_openevolve_handler(tmp_path, client=client)

    with pytest.raises(JobRecoveryRequiredError):
        handler(
            make_job(
                "openevolve.run",
                {"run_id": "core-evolution-005"},
                "openevolve:core-evolution-005",
            )
        )

    assert client.calls == []
    assert [event.status for event in audit.events] == ["started", "failed"]


def test_openevolve_handler_rejects_wrong_key_and_retryable_job(
    tmp_path: Path,
) -> None:
    handler, client, _, _ = make_openevolve_handler(tmp_path)

    for job in [
        make_job(
            "openevolve.run",
            {"run_id": "core-evolution-006"},
            "wrong-key",
        ),
        make_job(
            "openevolve.run",
            {"run_id": "core-evolution-007"},
            "openevolve:core-evolution-007",
            max_attempts=2,
        ),
    ]:
        with pytest.raises(ValueError):
            handler(job)

    assert client.calls == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"iterations": 0},
        {"iterations": 1_001},
        {"output_parent": "../outside"},
        {"initial_program": "../initial.py"},
        {"target_score": float("nan")},
    ],
)
def test_openevolve_handler_factory_rejects_unsafe_configuration(
    tmp_path: Path,
    kwargs: dict[str, object],
) -> None:
    store = FakeOpenEvolveRunStore()
    audit = FakeAuditStore()
    values: dict[str, Any] = {
        "client": FakeOpenEvolveClient(tmp_path),
        "initial_program": "initial.py",
        "evaluation_bundle": "evaluation",
        "evaluator_file": "evaluator.py",
        "config_file": "config.yaml",
        "iterations": 10,
        "run_store": store,
        "audit_store": audit,
    }
    values.update(kwargs)
    with pytest.raises((ValueError, TypeError)):
        create_openevolve_run_handler(**values)  # type: ignore[arg-type]
