"""Host-configured handlers that connect durable jobs to OPMF evolution engines."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from time import monotonic_ns
from typing import Any

from opmf.integrations.arsi_bridge import ArsiClient, ArsiTimeoutError
from opmf.integrations.openevolve import OpenEvolveClient, OpenEvolveRunResult
from opmf.memory.audit import AuditEvent, AuditStore
from opmf.memory.jobs import Job, normalize_json_mapping
from opmf.memory.openevolve import OpenEvolveRunStore


class EvolutionJobError(RuntimeError):
    """Base error for a bounded evolution job."""


class EvolutionEngineReportedFailure(EvolutionJobError):
    """An evolution engine completed its command but reported a failed run."""


class JobRecoveryRequiredError(EvolutionJobError):
    """A previous execution left state that must be inspected before retrying."""


_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _validate_job_identity(
    job: Job,
    *,
    expected_type: str,
    payload_field: str,
    idempotency_prefix: str,
) -> str:
    if job.job_type != expected_type:
        raise ValueError(f"handler only accepts {expected_type} jobs")
    if job.max_attempts != 1:
        raise ValueError(
            f"{expected_type} jobs must have max_attempts=1 until safe resume is implemented"
        )
    if set(job.payload) != {payload_field}:
        raise ValueError(f"{expected_type} payload must contain only {payload_field}")
    item_id = job.payload[payload_field]
    if not isinstance(item_id, str) or not _JOB_ID.fullmatch(item_id):
        raise ValueError(f"{payload_field} must contain 1-128 safe characters")
    if job.idempotency_key != f"{idempotency_prefix}{item_id}":
        raise ValueError(
            f"idempotency_key must be the stable key {idempotency_prefix}<id>"
        )
    return item_id


def _audit_start(
    audit_store: AuditStore | None,
    *,
    operation: str,
    item_id: str,
    actor_id: str,
) -> int | None:
    if audit_store is None:
        return None
    audit_store.record(
        AuditEvent(
            operation=operation,
            status="started",
            experiment_id=item_id,
            actor=actor_id,
        )
    )
    return monotonic_ns()


def _audit_finish(
    audit_store: AuditStore | None,
    *,
    operation: str,
    item_id: str,
    actor_id: str,
    started_at: int | None,
    status: str,
    error_type: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> None:
    if audit_store is None or started_at is None:
        return
    audit_store.record(
        AuditEvent(
            operation=operation,
            status=status,
            experiment_id=item_id,
            actor=actor_id,
            duration_ms=max(0, (monotonic_ns() - started_at) // 1_000_000),
            error_type=error_type,
            metadata=dict(metadata or {}),
        )
    )


def create_arsi_run_handler(
    client: ArsiClient,
    *,
    timeout_seconds: int = 900,
    audit_store: AuditStore | None = None,
    actor_id: str = "opmf-worker",
) -> Callable[[Job], Mapping[str, Any]]:
    """Create a non-resuming ARSI handler with a stable experiment ID.

    ARSI experiments are deliberately limited to one job attempt. If a worker
    loses its lease or process after ARSI starts, the job is not replayed; the
    persisted ARSI record must be inspected before an operator schedules a new
    operation.
    """
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int):
        raise TypeError("timeout_seconds must be an integer")
    if not 1 <= timeout_seconds <= 86_400:
        raise ValueError("timeout_seconds must be between 1 and 86400")
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise ValueError("actor_id must be a non-empty string")

    def handle(job: Job) -> Mapping[str, Any]:
        experiment_id = _validate_job_identity(
            job,
            expected_type="arsi.run",
            payload_field="experiment_id",
            idempotency_prefix="arsi:",
        )
        operation = "arsi.worker_run"
        started_at = _audit_start(
            audit_store,
            operation=operation,
            item_id=experiment_id,
            actor_id=actor_id,
        )
        try:
            # Never pass resume=True from a queue retry or model-controlled payload.
            result = client.run(
                experiment_id,
                timeout_seconds=timeout_seconds,
                resume=False,
            )
            if result.status != "succeeded":
                raise EvolutionEngineReportedFailure(
                    f"ARSI reported terminal status {result.status!r}"
                )
            response = normalize_json_mapping(
                {
                    "experiment_id": experiment_id,
                    "engine_status": result.status,
                    "result": result.payload,
                },
                label="ARSI job result",
            )
        except Exception as exc:  # noqa: BLE001
            _audit_finish(
                audit_store,
                operation=operation,
                item_id=experiment_id,
                actor_id=actor_id,
                started_at=started_at,
                status="timed_out" if isinstance(exc, ArsiTimeoutError) else "failed",
                error_type=type(exc).__name__,
            )
            raise

        _audit_finish(
            audit_store,
            operation=operation,
            item_id=experiment_id,
            actor_id=actor_id,
            started_at=started_at,
            status="succeeded",
            metadata={"engine_status": result.status},
        )
        return response

    return handle


def create_openevolve_run_handler(
    client: OpenEvolveClient,
    *,
    initial_program: str,
    evaluation_bundle: str,
    evaluator_file: str,
    config_file: str,
    iterations: int,
    run_store: OpenEvolveRunStore,
    audit_store: AuditStore,
    actor_id: str = "opmf-worker",
    target_score: float | None = None,
    output_parent: str = "openevolve-runs",
    max_bundle_bytes: int = 100_000_000,
    max_bundle_files: int = 2_000,
    max_candidate_bytes: int = 2_000_000,
) -> Callable[[Job], Mapping[str, Any]]:
    """Create a host-configured OpenEvolve handler with crash-safe replay checks.

    A saved summary is returned without rerunning the engine. If an output
    directory exists but no summary was persisted, the handler refuses to
    overwrite it and raises JobRecoveryRequiredError. Automatic queue retries
    remain disabled for this operation (max_attempts=1).
    """
    for name, value in (
        ("initial_program", initial_program),
        ("evaluation_bundle", evaluation_bundle),
        ("evaluator_file", evaluator_file),
        ("config_file", config_file),
        ("actor_id", actor_id),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string")
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"{name} must be a safe relative path")
    output_path = Path(output_parent)
    if (
        not isinstance(output_parent, str)
        or not output_parent.strip()
        or output_path.is_absolute()
        or ".." in output_path.parts
    ):
        raise ValueError("output_parent must be a safe relative path")
    if isinstance(iterations, bool) or not isinstance(iterations, int):
        raise TypeError("iterations must be an integer")
    if not 1 <= iterations <= 1_000:
        raise ValueError("iterations must be between 1 and 1000")
    if target_score is not None:
        if isinstance(target_score, bool) or not isinstance(target_score, (int, float)):
            raise TypeError("target_score must be numeric")
        if not math.isfinite(float(target_score)):
            raise ValueError("target_score must be finite")
    for name, value in (
        ("max_bundle_bytes", max_bundle_bytes),
        ("max_bundle_files", max_bundle_files),
        ("max_candidate_bytes", max_candidate_bytes),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} must be an integer")
        if value < 1:
            raise ValueError(f"{name} must be at least 1")

    def handle(job: Job) -> Mapping[str, Any]:
        run_id = _validate_job_identity(
            job,
            expected_type="openevolve.run",
            payload_field="run_id",
            idempotency_prefix="openevolve:",
        )
        operation = "openevolve.worker_run"
        started_at = _audit_start(
            audit_store,
            operation=operation,
            item_id=run_id,
            actor_id=actor_id,
        )
        try:
            existing = run_store.get(run_id)
            if existing is not None:
                response = normalize_json_mapping(
                    {"run_id": run_id, "reused_saved_result": True, **existing},
                    label="stored OpenEvolve job result",
                )
                _audit_finish(
                    audit_store,
                    operation=operation,
                    item_id=run_id,
                    actor_id=actor_id,
                    started_at=started_at,
                    status="succeeded",
                    metadata={"reused_saved_result": True},
                )
                return response

            output_dir = client.workspace / output_path / run_id
            if output_dir.is_symlink() or output_dir.exists():
                raise JobRecoveryRequiredError(
                    "OpenEvolve output exists without a saved summary; inspect the run directory before retrying"
                )

            result = client.run(
                initial_program=initial_program,
                evaluation_bundle=evaluation_bundle,
                evaluator_file=evaluator_file,
                config_file=config_file,
                iterations=iterations,
                run_id=run_id,
                target_score=target_score,
                output_parent=output_parent,
                max_bundle_bytes=max_bundle_bytes,
                max_bundle_files=max_bundle_files,
                max_candidate_bytes=max_candidate_bytes,
            )
            run_store.save(result)
            response = _openevolve_summary(result)
        except Exception as exc:  # noqa: BLE001
            _audit_finish(
                audit_store,
                operation=operation,
                item_id=run_id,
                actor_id=actor_id,
                started_at=started_at,
                status="failed",
                error_type=type(exc).__name__,
            )
            raise

        _audit_finish(
            audit_store,
            operation=operation,
            item_id=run_id,
            actor_id=actor_id,
            started_at=started_at,
            status="succeeded",
            metadata={
                "best_score": result.best_score,
                "best_code_sha256": result.best_code_sha256,
                "iterations": iterations,
            },
        )
        return response

    return handle


def _openevolve_summary(result: OpenEvolveRunResult) -> dict[str, Any]:
    return normalize_json_mapping(
        {
            "run_id": result.run_id,
            "best_score": result.best_score,
            "metrics": dict(result.metrics),
            "best_code_path": result.best_code_path,
            "best_code_sha256": result.best_code_sha256,
            "output_dir": result.output_dir,
            "reused_saved_result": False,
        },
        label="OpenEvolve job result",
    )
