"""No-network Docker validation for generated customer projects."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from opmf.sandbox import DockerSandboxRunner, SandboxConfig


class SandboxRunner(Protocol):
    def run(self, command: list[str], workspace: str | Path) -> Any:
        ...


class DockerProductValidator:
    """Run generated project tests in a read-only, no-network container."""

    def __init__(
        self,
        *,
        runner: SandboxRunner | None = None,
        image: str = "python:3.12-slim",
        timeout_seconds: float = 90,
    ) -> None:
        self.runner = runner or DockerSandboxRunner(
            SandboxConfig(
                image=image,
                timeout_seconds=timeout_seconds,
                memory_limit="512m",
                cpu_limit=1,
                pids_limit=64,
                tmpfs_size="64m",
                max_output_chars=8_000,
            )
        )

    def validate(self, workspace: Path) -> dict[str, Any]:
        result = self.runner.run(
            ["python", "-I", "tests/run_tests.py"],
            workspace,
        )
        if result.timed_out:
            details = "\n".join(
                part
                for part in (result.stdout, result.stderr)
                if part
            )
            raise RuntimeError(
                "generated product tests timed out in Docker. "
                f"Output:\n{details[-6_000:]}"
            )
        if result.return_code != 0:
            details = "\n".join(
                part
                for part in (result.stdout, result.stderr)
                if part
            )
            raise RuntimeError(
                "generated product tests failed in Docker "
                f"(return_code={result.return_code}). Output:\n{details[-6_000:]}"
            )
        return {
            "status": "passed",
            "engine": "docker",
            "return_code": result.return_code,
            "duration_seconds": round(float(result.duration_seconds), 3),
        }
