"""Agno Toolkit exposing owner-configured, persisted OpenEvolve runs."""

from __future__ import annotations  # noqa: I001

import math
import re
from time import monotonic_ns
from typing import Any

from opmf.integrations.openevolve import OpenEvolveClient, OpenEvolveRunResult
from opmf.memory.audit import AuditEvent, AuditStore
from opmf.memory.openevolve import OpenEvolveRunStore


_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def create_openevolve_toolkit(
    client: OpenEvolveClient,
    *,
    initial_program: str,
    evaluation_bundle: str,
    evaluator_file: str,
    config_file: str,
    iterations: int,
    run_store: OpenEvolveRunStore,
    audit_store: AuditStore,
    actor_id: str = "opmf-agent",
    target_score: float | None = None,
    output_parent: str = "openevolve-runs",
    max_bundle_bytes: int = 100_000_000,
    max_bundle_files: int = 2_000,
    max_candidate_bytes: int = 2_000_000,
) -> Any:
    """Create an Agno Toolkit with fixed OpenEvolve inputs and durable results.

    The host application supplies all source/config paths, iteration budget,
    target, workspace, and Docker settings. The model receives only a run ID
    and cannot alter those execution parameters.
    """
    for name, value in (
        ("initial_program", initial_program),
        ("evaluation_bundle", evaluation_bundle),
        ("evaluator_file", evaluator_file),
        ("config_file", config_file),
        ("output_parent", output_parent),
        ("actor_id", actor_id),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string")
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

    try:
        from agno.tools import Toolkit
    except ImportError as exc:
        raise RuntimeError(
            "Agno Toolkit is unavailable; install opmf-core[runtime]."
        ) from exc

    class OPMFOpenEvolveToolkit(Toolkit):
        def __init__(self) -> None:
            self._client = client
            self._initial_program = initial_program
            self._evaluation_bundle = evaluation_bundle
            self._evaluator_file = evaluator_file
            self._config_file = config_file
            self._iterations = iterations
            self._run_store = run_store
            self._audit_store = audit_store
            self._actor_id = actor_id
            self._target_score = target_score
            self._output_parent = output_parent
            self._max_bundle_bytes = max_bundle_bytes
            self._max_bundle_files = max_bundle_files
            self._max_candidate_bytes = max_candidate_bytes
            super().__init__(
                name="opmf_openevolve",
                tools=[
                    self.run_code_evolution,
                    self.show_code_evolution,
                ],
                instructions=(
                    "Use run_code_evolution only when the user or an approved "
                    "schedule explicitly requests a code-evolution run. All "
                    "program paths, evaluator, model configuration, Docker "
                    "settings, target score, output parent, and iteration "
                    "budget are fixed by the host and cannot be changed. "
                    "Before starting, check show_code_evolution for the same "
                    "run ID. Never retry a run whose outcome is uncertain; "
                    "inspect its stored summary and output directory first. "
                    "A higher score is meaningful only relative to the "
                    "trusted evaluator and its baseline. Never claim that a "
                    "candidate is safe or deployable solely because it scored "
                    "well. This toolkit cannot edit the initial program, "
                    "write Git branches, merge, or deploy."
                ),
            )

        def _audit_start(self, operation: str, run_id: str) -> int:
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status="started",
                    experiment_id=run_id,
                    actor=self._actor_id,
                )
            )
            return monotonic_ns()

        def _audit_finish(
            self,
            operation: str,
            run_id: str,
            started_at: int,
            *,
            status: str,
            error_type: str | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> None:
            duration_ms = max(0, (monotonic_ns() - started_at) // 1_000_000)
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status=status,
                    experiment_id=run_id,
                    actor=self._actor_id,
                    duration_ms=duration_ms,
                    error_type=error_type,
                    metadata=metadata or {},
                )
            )

        def _validate_run_id(self, run_id: str) -> None:
            if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
                raise ValueError("run_id must contain 1-128 letters, digits, dots, underscores or hyphens")
            if self._run_store.get(run_id) is not None:
                raise FileExistsError(
                    f"OpenEvolve run {run_id} already exists; inspect it with show_code_evolution"
                )

        def run_code_evolution(self, run_id: str) -> dict[str, Any]:
            """Run the host-configured OpenEvolve experiment and persist its summary."""
            self._validate_run_id(run_id)
            operation = "openevolve.run"
            started_at = self._audit_start(operation, run_id)
            try:
                result = self._client.run(
                    initial_program=self._initial_program,
                    evaluation_bundle=self._evaluation_bundle,
                    evaluator_file=self._evaluator_file,
                    config_file=self._config_file,
                    iterations=self._iterations,
                    run_id=run_id,
                    target_score=self._target_score,
                    output_parent=self._output_parent,
                    max_bundle_bytes=self._max_bundle_bytes,
                    max_bundle_files=self._max_bundle_files,
                    max_candidate_bytes=self._max_candidate_bytes,
                )
                self._run_store.save(result)
            except Exception as exc:
                self._audit_finish(
                    operation,
                    run_id,
                    started_at,
                    status="failed",
                    error_type=type(exc).__name__,
                )
                raise

            self._audit_finish(
                operation,
                run_id,
                started_at,
                status="succeeded",
                metadata={
                    "best_score": result.best_score,
                    "best_code_sha256": result.best_code_sha256,
                    "iterations": self._iterations,
                },
            )
            return self._summary(result)

        def show_code_evolution(self, run_id: str) -> dict[str, Any]:
            """Read a persisted OpenEvolve summary without rerunning the engine."""
            if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
                raise ValueError("run_id must contain 1-128 letters, digits, dots, underscores or hyphens")
            started_at = self._audit_start("openevolve.show", run_id)
            try:
                result = self._run_store.get(run_id)
                if result is None:
                    self._audit_finish(
                        "openevolve.show",
                        run_id,
                        started_at,
                        status="failed",
                        error_type="RunNotFound",
                    )
                    return {"run_id": run_id, "found": False}
            except Exception as exc:
                self._audit_finish(
                    "openevolve.show",
                    run_id,
                    started_at,
                    status="failed",
                    error_type=type(exc).__name__,
                )
                raise

            self._audit_finish(
                "openevolve.show",
                run_id,
                started_at,
                status="succeeded",
                metadata={"best_score": result.get("best_score")},
            )
            return {"run_id": run_id, "found": True, **result}

        @staticmethod
        def _summary(result: OpenEvolveRunResult) -> dict[str, Any]:
            return {
                "run_id": result.run_id,
                "best_score": result.best_score,
                "metrics": dict(result.metrics),
                "best_code_path": result.best_code_path,
                "best_code_sha256": result.best_code_sha256,
                "output_dir": result.output_dir,
            }

    return OPMFOpenEvolveToolkit()
