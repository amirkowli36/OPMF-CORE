"""Agno Toolkit exposing the bounded OPMF-to-ARSI bridge."""

from __future__ import annotations

from typing import Any

from opmf.integrations.arsi_bridge import ArsiClient


def create_arsi_toolkit(
    client: ArsiClient,
    *,
    max_run_seconds: int = 900,
    doctor_timeout_seconds: int = 120,
    show_timeout_seconds: int = 60,
) -> Any:
    """Create an Agno Toolkit with bounded ARSI doctor/run/show tools.

    Agno is imported lazily so the OPMF core and ARSI bridge remain usable
    without the optional Agno runtime extra.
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
                    "uncertain run automatically. After a run, inspect it with "
                    "show_experiment. Do not claim improvement without comparing "
                    "the selected measurement with its baseline. This toolkit "
                    "does not deploy or merge candidates."
                ),
            )

        def doctor_recipe(self) -> dict[str, Any]:
            """Validate the configured ARSI Recipe and report readiness checks."""
            return self._client.doctor(
                timeout_seconds=self._doctor_timeout_seconds
            ).payload

        def run_experiment(self, experiment_id: str) -> dict[str, Any]:
            """Run one bounded ARSI experiment using the configured Recipe."""
            result = self._client.run(
                experiment_id,
                timeout_seconds=self._max_run_seconds,
            )
            return {
                "experiment_id": experiment_id,
                "status": result.status,
                "result": result.payload,
            }

        def show_experiment(self, experiment_id: str) -> dict[str, Any]:
            """Read an existing ARSI experiment record without replaying it."""
            return self._client.show(
                experiment_id,
                timeout_seconds=self._show_timeout_seconds,
            ).payload

    return OPMFArsiToolkit()
