"""Agno Toolkit exposing the bounded OPMF-to-ARSI bridge."""

from __future__ import annotations

from time import monotonic_ns
from typing import Any

from opmf.integrations.arsi_bridge import ArsiClient, ArsiTimeoutError
from opmf.memory.audit import AuditEvent, AuditStore


def create_arsi_toolkit(
    client: ArsiClient,
    *,
    max_run_seconds: int = 900,
    doctor_timeout_seconds: int = 120,
    show_timeout_seconds: int = 60,
    audit_store: AuditStore | None = None,
    actor_id: str = "opmf-agent",
) -> Any:
    """Create an Agno Toolkit with bounded ARSI tools and optional audit logging.

    Agno is imported lazily so the OPMF core and ARSI bridge remain usable
    without the optional Agno runtime extra. If auditing is enabled, the
    operation-start event must persist before ARSI is invoked.
    """
    for name, value in (
        ("max_run_seconds", max_run_seconds),
        ("doctor_timeout_seconds", doctor_timeout_seconds),
        ("show_timeout_seconds", show_timeout_seconds),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} must be an integer")
        if not 1 <= value <= 86_400:
            raise ValueError(f"{name} must be between 1 and 86400")
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise ValueError("actor_id must be a non-empty string")

    try:
        from agno.tools import Toolkit
    except ImportError as exc:
        raise RuntimeError(
            "Agno Toolkit is unavailable; install opmf-core[runtime]."
        ) from exc

    class OPMFArsiToolkit(Toolkit):
        def __init__(self) -> None:
            self._client = client
            self._max_run_seconds = max_run_seconds
            self._doctor_timeout_seconds = doctor_timeout_seconds
            self._show_timeout_seconds = show_timeout_seconds
            self._audit_store = audit_store
            self._actor_id = actor_id
            super().__init__(
                name="opmf_arsi",
                tools=[
                    self.doctor_recipe,
                    self.run_experiment,
                    self.show_experiment,
                ],
                instructions=(
                    "Use doctor_recipe before starting an experiment. "
                    "Only start a new experiment when the user or an approved "
                    "schedule explicitly requests it. Never retry or resume an "
                    "uncertain run automatically. If an audit write fails after "
                    "an operation, treat its outcome as uncertain and inspect it "
                    "with show_experiment before considering any retry. After a "
                    "run, inspect it with show_experiment. Do not claim improvement "
                    "without comparing the selected measurement with its baseline. "
                    "This toolkit does not deploy or merge candidates."
                ),
            )

        def _audit_start(self, operation: str, experiment_id: str | None) -> int | None:
            if self._audit_store is None:
                return None
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status="started",
                    experiment_id=experiment_id,
                    actor=self._actor_id,
                )
            )
            return monotonic_ns()

        def _audit_finish(
            self,
            operation: str,
            experiment_id: str | None,
            started_at: int | None,
            *,
            status: str,
            error_type: str | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> None:
            if self._audit_store is None or started_at is None:
                return
            duration_ms = max(0, (monotonic_ns() - started_at) // 1_000_000)
            self._audit_store.record(
                AuditEvent(
                    operation=operation,
                    status=status,
                    experiment_id=experiment_id,
                    actor=self._actor_id,
                    duration_ms=duration_ms,
                    error_type=error_type,
                    metadata=metadata or {},
                )
            )

        def _audit_failure(
            self,
            operation: str,
            experiment_id: str | None,
            started_at: int | None,
            error: Exception,
        ) -> None:
            status = "timed_out" if isinstance(error, ArsiTimeoutError) else "failed"
            self._audit_finish(
                operation,
                experiment_id,
                started_at,
                status=status,
                error_type=type(error).__name__,
            )

        def doctor_recipe(self) -> dict[str, Any]:
            """Validate the configured ARSI Recipe and report readiness checks."""
            started_at = self._audit_start("doctor", None)
            try:
                result = self._client.doctor(
                    timeout_seconds=self._doctor_timeout_seconds
                )
            except Exception as exc:
                self._audit_failure("doctor", None, started_at, exc)
                raise
            self._audit_finish(
                "doctor",
                None,
                started_at,
                status="succeeded",
                metadata={"recipe_id": result.payload.get("recipeId")},
            )
            return result.payload

        def run_experiment(self, experiment_id: str) -> dict[str, Any]:
            """Run one bounded ARSI experiment using the configured Recipe."""
            started_at = self._audit_start("run", experiment_id)
            try:
                result = self._client.run(
                    experiment_id,
                    timeout_seconds=self._max_run_seconds,
                )
            except Exception as exc:
                self._audit_failure("run", experiment_id, started_at, exc)
                raise
            status = "succeeded" if result.status == "succeeded" else "failed"
            self._audit_finish(
                "run",
                experiment_id,
                started_at,
                status=status,
                metadata={"result_status": result.status},
            )
            return {
                "experiment_id": experiment_id,
                "status": result.status,
                "result": result.payload,
            }

        def show_experiment(self, experiment_id: str) -> dict[str, Any]:
            """Read an existing ARSI experiment record without replaying it."""
            started_at = self._audit_start("show", experiment_id)
            try:
                result = self._client.show(
                    experiment_id,
                    timeout_seconds=self._show_timeout_seconds,
                )
            except Exception as exc:
                self._audit_failure("show", experiment_id, started_at, exc)
                raise
            self._audit_finish(
                "show",
                experiment_id,
                started_at,
                status="succeeded",
                metadata={"experiment_status": result.payload.get("status")},
            )
            return result.payload

    return OPMFArsiToolkit()
