"""OpenEvolve integration with container-isolated candidate evaluation."""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar
from uuid import uuid4

from opmf.sandbox import DockerSandboxRunner, SandboxConfig, SandboxResult


class OpenEvolveIntegrationError(RuntimeError):
    """Base error for OpenEvolve integration failures."""


class OpenEvolveUnavailableError(OpenEvolveIntegrationError):
    """Raised when the optional OpenEvolve package is not installed."""


class OpenEvolveEvaluationError(OpenEvolveIntegrationError):
    """Raised when sandboxed evaluation fails or returns invalid data."""


@dataclass(frozen=True, slots=True)
class OpenEvolveRunResult:
    """Small, serializable summary of one completed OpenEvolve run."""

    run_id: str
    best_score: float
    metrics: Mapping[str, Any]
    best_code_path: str | None
    best_code_sha256: str | None
    output_dir: str


class OpenEvolveSandboxEvaluator:
    """Evaluate OpenEvolve candidates inside a no-network Docker sandbox.

    The host-side evaluator only copies candidate/evaluation files and invokes
    Docker. Candidate code and the user evaluation module are imported only
    inside the container. The evaluation bundle must be trusted, self-contained,
    and compatible with the configured container image.
    """

    _IGNORED_NAMES: ClassVar[set[str]] = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
    }

    def __init__(
        self,
        *,
        evaluation_bundle: str | Path,
        evaluator_file: str,
        runner: DockerSandboxRunner | None = None,
        max_bundle_bytes: int = 100_000_000,
        max_bundle_files: int = 2_000,
        max_candidate_bytes: int = 2_000_000,
    ) -> None:
        self.evaluation_bundle = Path(evaluation_bundle).expanduser().resolve(strict=True)
        if not self.evaluation_bundle.is_dir():
            raise ValueError("evaluation_bundle must be an existing directory")
        if not isinstance(evaluator_file, str) or not evaluator_file:
            raise ValueError("evaluator_file must be a non-empty relative path")
        evaluator_relative = Path(evaluator_file)
        if evaluator_relative.is_absolute() or ".." in evaluator_relative.parts:
            raise ValueError("evaluator_file must remain inside evaluation_bundle")
        self.evaluator_file = evaluator_relative.as_posix()
        evaluator_path = (self.evaluation_bundle / evaluator_relative).resolve(strict=True)
        if not evaluator_path.is_relative_to(self.evaluation_bundle):
            raise ValueError("evaluator_file must remain inside evaluation_bundle")
        if not evaluator_path.is_file() or evaluator_path.suffix != ".py":
            raise ValueError("evaluator_file must be an existing Python file")

        for name, value in (
            ("max_bundle_bytes", max_bundle_bytes),
            ("max_bundle_files", max_bundle_files),
            ("max_candidate_bytes", max_candidate_bytes),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer")
            if value < 1:
                raise ValueError(f"{name} must be at least 1")

        self.max_bundle_bytes = max_bundle_bytes
        self.max_bundle_files = max_bundle_files
        self.max_candidate_bytes = max_candidate_bytes
        self.runner = runner or DockerSandboxRunner(
            SandboxConfig(
                image="opmf-openevolve-evaluator:0.1.0",
                timeout_seconds=120,
                memory_limit="1g",
                cpu_limit=2.0,
                pids_limit=64,
                tmpfs_size="64m",
                max_output_chars=32_768,
            )
        )

    def evaluate(self, program_path: str | Path) -> dict[str, Any]:
        """Run one candidate against the trusted evaluation bundle in Docker."""
        candidate = Path(program_path).expanduser().resolve(strict=True)
        if not candidate.is_file() or candidate.suffix != ".py":
            raise ValueError("OpenEvolve v1 sandbox evaluator accepts Python files only")
        if candidate.stat().st_size > self.max_candidate_bytes:
            raise ValueError("candidate program exceeds max_candidate_bytes")

        with tempfile.TemporaryDirectory(prefix="opmf-openevolve-eval-") as temp_dir:
            workspace = Path(temp_dir)
            bundle_target = workspace / "evaluation"
            self._copy_bundle(bundle_target)

            candidate_name = f"candidate{candidate.suffix}"
            shutil.copyfile(candidate, workspace / candidate_name)
            worker_source = Path(__file__).with_name("openevolve_eval_worker.py")
            if not worker_source.is_file():
                raise OpenEvolveIntegrationError("OPMF OpenEvolve evaluation worker is missing")
            shutil.copyfile(worker_source, workspace / "opmf_eval_worker.py")

            # TemporaryDirectory defaults to mode 0700. Some Docker daemons
            # run rootless or map container UIDs, so the read-only bind mount
            # may otherwise be unreadable. This workspace contains only the
            # candidate, worker, and the trusted bundle (environment files
            # are excluded) and is deleted as soon as evaluation completes.
            workspace.chmod(0o755)

            command = (
                "python",
                "-I",
                "/workspace/opmf_eval_worker.py",
                "--program",
                f"/workspace/{candidate_name}",
                "--evaluator",
                f"/workspace/evaluation/{self.evaluator_file}",
                "--bundle-root",
                "/workspace/evaluation",
            )
            result = self.runner.run(command, workspace)
            return self._parse_sandbox_result(result)

    def _copy_bundle(self, destination: Path) -> None:
        files: list[Path] = []
        total_bytes = 0

        for path in self.evaluation_bundle.rglob("*"):
            relative = path.relative_to(self.evaluation_bundle)
            if any(part in self._IGNORED_NAMES for part in relative.parts):
                continue
            if path.is_symlink():
                raise ValueError(f"evaluation bundle cannot contain symlinks: {relative}")
            if path.is_dir():
                continue
            if not path.is_file():
                raise ValueError(f"evaluation bundle contains an unsupported file: {relative}")
            if path.name == ".env" or path.name.startswith(".env."):
                continue
            files.append(path)
            total_bytes += path.stat().st_size
            if len(files) > self.max_bundle_files:
                raise ValueError("evaluation bundle exceeds max_bundle_files")
            if total_bytes > self.max_bundle_bytes:
                raise ValueError("evaluation bundle exceeds max_bundle_bytes")

        destination.mkdir(parents=True, exist_ok=True)
        for source in files:
            relative = source.relative_to(self.evaluation_bundle)
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    @staticmethod
    def _parse_sandbox_result(result: SandboxResult) -> dict[str, Any]:
        if result.timed_out:
            raise OpenEvolveEvaluationError("candidate evaluation exceeded the Docker timeout")
        if result.return_code != 0:
            detail = result.stderr.strip()[:2_000]
            message = f"sandboxed evaluator exited with code {result.return_code}"
            if detail:
                message += f": {detail}"
            raise OpenEvolveEvaluationError(message)

        def reject_nonstandard_constant(value: str) -> None:
            raise ValueError(f"non-standard JSON constant: {value}")

        try:
            payload = json.loads(
                result.stdout,
                parse_constant=reject_nonstandard_constant,
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise OpenEvolveEvaluationError(
                "sandboxed evaluator returned invalid JSON"
            ) from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("metrics"), dict):
            raise OpenEvolveEvaluationError(
                "sandboxed evaluator response must contain a metrics object"
            )
        metrics = payload["metrics"]
        if not metrics or any(not isinstance(key, str) for key in metrics):
            raise OpenEvolveEvaluationError("sandboxed evaluator returned empty or invalid metrics")
        numeric_metrics = [
            value
            for value in metrics.values()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        ]
        if not numeric_metrics or any(not math.isfinite(float(value)) for value in numeric_metrics):
            raise OpenEvolveEvaluationError(
                "sandboxed evaluator must return at least one finite numeric metric"
            )
        return metrics


class OpenEvolveClient:
    """Run OpenEvolve in the host process while isolating candidate evaluation."""

    def __init__(
        self,
        *,
        workspace: str | Path,
        sandbox_config: SandboxConfig | None = None,
        runner: DockerSandboxRunner | None = None,
    ) -> None:
        self.workspace = Path(workspace).expanduser().resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError("workspace must be an existing directory")
        if runner is not None and sandbox_config is not None:
            raise ValueError("provide runner or sandbox_config, not both")
        self.runner = runner or DockerSandboxRunner(sandbox_config)

    def run(
        self,
        *,
        initial_program: str | Path,
        evaluation_bundle: str | Path,
        evaluator_file: str,
        config_file: str | Path,
        iterations: int,
        run_id: str | None = None,
        target_score: float | None = None,
        output_parent: str | Path = "openevolve-runs",
        max_bundle_bytes: int = 100_000_000,
        max_bundle_files: int = 2_000,
        max_candidate_bytes: int = 2_000_000,
    ) -> OpenEvolveRunResult:
        """Run a bounded OpenEvolve experiment and retain outputs in a new run dir."""
        if isinstance(iterations, bool) or not isinstance(iterations, int):
            raise TypeError("iterations must be an integer")
        if not 1 <= iterations <= 100_000:
            raise ValueError("iterations must be between 1 and 100000")
        if target_score is not None:
            if isinstance(target_score, bool) or not isinstance(target_score, (int, float)):
                raise TypeError("target_score must be numeric")
            if not math.isfinite(float(target_score)):
                raise ValueError("target_score must be finite")

        selected_run_id = run_id or uuid4().hex
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", selected_run_id):
            raise ValueError("run_id contains unsupported characters")

        initial_path = self._workspace_path(initial_program, "initial_program")
        config_path = self._workspace_path(config_file, "config_file")
        bundle_path = self._workspace_path(evaluation_bundle, "evaluation_bundle")
        if not initial_path.is_file() or initial_path.suffix != ".py":
            raise ValueError("initial_program must be an existing Python file")
        if not config_path.is_file():
            raise ValueError("config_file must be an existing file")
        if not bundle_path.is_dir():
            raise ValueError("evaluation_bundle must be an existing directory")

        parent_path = self._workspace_path(output_parent, "output_parent", must_exist=False)
        parent_path.mkdir(parents=True, exist_ok=True)
        output_path_unresolved = parent_path / selected_run_id
        if output_path_unresolved.is_symlink():
            raise ValueError("output directory cannot be a symlink")
        output_path = output_path_unresolved.resolve()
        if not output_path.is_relative_to(self.workspace):
            raise ValueError("output directory must remain inside workspace")
        if output_path.exists():
            raise FileExistsError(f"OpenEvolve run output already exists: {output_path}")
        if initial_path.is_relative_to(output_path) or output_path == initial_path.parent:
            raise ValueError("output directory cannot contain or replace the initial program")
        if output_path.is_relative_to(bundle_path) or bundle_path.is_relative_to(output_path):
            raise ValueError("output directory cannot overlap the evaluation bundle")

        try:
            api = importlib.import_module("openevolve.api")
            config_module = importlib.import_module("openevolve.config")
        except ImportError as exc:
            raise OpenEvolveUnavailableError(
                "OpenEvolve is not installed; install opmf-core[openevolve]."
            ) from exc

        config = config_module.load_config(str(config_path))
        models = getattr(getattr(config, "llm", None), "models", None)
        if not models:
            raise ValueError("OpenEvolve config must define at least one LLM model")
        evaluator_config = getattr(config, "evaluator", None)
        if evaluator_config is None:
            raise ValueError("OpenEvolve config is missing evaluator settings")

        sandbox_timeout = float(self.runner.config.timeout_seconds)
        evaluator_config.timeout = max(evaluator_config.timeout, sandbox_timeout + 5)

        evaluator = OpenEvolveSandboxEvaluator(
            evaluation_bundle=bundle_path,
            evaluator_file=evaluator_file,
            runner=self.runner,
            max_bundle_bytes=max_bundle_bytes,
            max_bundle_files=max_bundle_files,
            max_candidate_bytes=max_candidate_bytes,
        )

        output_path.mkdir(parents=True, exist_ok=False)
        result = api.run_evolution(
            initial_program=str(initial_path),
            evaluator=evaluator,
            config=config,
            iterations=iterations,
            output_dir=str(output_path),
            cleanup=True,
            target_score=target_score,
        )

        best_code = getattr(result, "best_code", "") or ""
        metrics = getattr(result, "metrics", {}) or {}
        best_score = getattr(result, "best_score", 0.0)
        if getattr(result, "best_program", None) is None or not best_code:
            raise OpenEvolveIntegrationError(
                f"OpenEvolve produced no valid candidate; inspect run output at {output_path}"
            )
        if isinstance(best_score, bool) or not isinstance(best_score, (int, float)):
            raise OpenEvolveIntegrationError("OpenEvolve returned an invalid best score")
        if not math.isfinite(float(best_score)):
            raise OpenEvolveIntegrationError("OpenEvolve returned a non-finite best score")
        if not isinstance(metrics, Mapping):
            raise OpenEvolveIntegrationError("OpenEvolve returned invalid metrics")

        best_code_path: str | None = None
        best_code_sha256: str | None = None
        if best_code:
            best_path = output_path / "best_candidate.py"
            best_path.write_text(best_code, encoding="utf-8")
            best_code_path = str(best_path)
            best_code_sha256 = hashlib.sha256(best_code.encode("utf-8")).hexdigest()

        return OpenEvolveRunResult(
            run_id=selected_run_id,
            best_score=float(best_score),
            metrics=dict(metrics),
            best_code_path=best_code_path,
            best_code_sha256=best_code_sha256,
            output_dir=str(output_path),
        )

    def _workspace_path(
        self,
        value: str | Path,
        label: str,
        *,
        must_exist: bool = True,
    ) -> Path:
        candidate = Path(value)
        if candidate.is_absolute():
            raise ValueError(f"{label} must be relative to the OPMF workspace")
        resolved = (self.workspace / candidate).resolve(strict=must_exist)
        if not resolved.is_relative_to(self.workspace):
            raise ValueError(f"{label} must remain inside the OPMF workspace")
        return resolved
