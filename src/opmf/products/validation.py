"""Run generated customer project tests in an isolated Docker sandbox."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Protocol
from opmf.sandbox import DockerSandboxRunner, SandboxConfig

class SandboxRunner(Protocol):
    def run(self, command: list[str], workspace: str | Path) -> Any: ...

class DockerProductValidator:
    def __init__(self, *, runner: SandboxRunner | None = None, image: str = "python:3.12-slim", timeout_seconds: float = 90) -> None:
        self.runner = runner or DockerSandboxRunner(SandboxConfig(image=image, timeout_seconds=timeout_seconds, memory_limit="512m", cpu_limit=1, pids_limit=64, tmpfs_size="64m", max_output_chars=8000))
    def validate(self, workspace: Path) -> dict[str, Any]:
        result = self.runner.run(["python", "-I", "tests/run_tests.py"], workspace)
        if result.timed_out: raise RuntimeError("generated product tests timed out")
        if result.return_code != 0: raise RuntimeError(f"generated product tests failed (return_code={result.return_code})")
        return {"status": "passed", "engine": "docker", "return_code": result.return_code, "duration_seconds": round(float(result.duration_seconds), 3)}
