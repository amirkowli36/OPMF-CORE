"""Bounded subprocess bridge to an independently installed ARSI CLI."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ArsiBridgeError(RuntimeError):
    """Base error for ARSI bridge failures."""


class ArsiUnavailableError(ArsiBridgeError):
    """Raised when the configured ARSI executable cannot be started."""


class ArsiTimeoutError(ArsiBridgeError):
    """Raised when an ARSI command exceeds its wall-clock limit."""


class ArsiProtocolError(ArsiBridgeError):
    """Raised when ARSI returns output that violates the JSON CLI contract."""


class ArsiCommandError(ArsiBridgeError):
    """Raised when the ARSI CLI exits unsuccessfully."""

    def __init__(self, command: Sequence[str], returncode: int, stderr: str) -> None:
        detail = stderr.strip()[:1000]
        message = f"ARSI command exited with code {returncode}: {' '.join(command)}"
        if detail:
            message += f"\n{detail}"
        super().__init__(message)
        self.returncode = returncode
        self.command = tuple(command)


@dataclass(frozen=True, slots=True)
class ArsiResult:
    """A completed ARSI CLI operation and its decoded JSON response."""

    command: tuple[str, ...]
    returncode: int
    payload: dict[str, Any]
    stdout: str
    stderr: str

    @property
    def status(self) -> str | None:
        value = self.payload.get("status")
        return value if isinstance(value, str) else None


class ArsiClient:
    """Run ARSI CLI commands in a fixed workspace without invoking a shell.

    ARSI remains a separate Node.js process and owns its own .rsi data store.
    A Recipe must define its own ARSI evaluation/operation/time budgets.
    This adapter adds an independent process timeout as a second boundary.
    """

    def __init__(
        self,
        *,
        workspace: str | Path,
        recipe_path: str | Path,
        command: Sequence[str] = ("arsi",),
        plugin_dirs: Sequence[str | Path] = (),
        timeout_seconds: float = 300,
        max_output_bytes: int = 2_000_000,
        environment: Mapping[str, str | None] | None = None,
    ) -> None:
        if not command or any(not isinstance(part, str) or not part for part in command):
            raise ValueError("command must contain non-empty strings")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
            raise TypeError("timeout_seconds must be a number")
        if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 86_400:
            raise ValueError("timeout_seconds must be between 0 and 86400")
        if isinstance(max_output_bytes, bool) or not isinstance(max_output_bytes, int):
            raise TypeError("max_output_bytes must be an integer")
        if not 1 <= max_output_bytes <= 20_000_000:
            raise ValueError("max_output_bytes must be between 1 and 20000000")

        self.workspace = Path(workspace).resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError("workspace must be an existing directory")
        self.recipe_path = self._workspace_path(recipe_path, "recipe_path")
        if not self.recipe_path.is_file():
            raise ValueError("recipe_path must point to an existing file")
        self.plugin_dirs = tuple(
            self._workspace_path(path, "plugin directory") for path in plugin_dirs
        )
        if any(not path.is_dir() for path in self.plugin_dirs):
            raise ValueError("every plugin directory must exist and be a directory")

        self.command = tuple(command)
        self.timeout_seconds = float(timeout_seconds)
        self.max_output_bytes = max_output_bytes
        self.environment = dict(environment or {})

        for key, value in self.environment.items():
            if not isinstance(key, str) or not key or (value is not None and not isinstance(value, str)):
                raise TypeError("environment must map non-empty names to strings or None")

    def doctor(self, *, timeout_seconds: float | None = None) -> ArsiResult:
        """Validate Recipe assembly and report ARSI prerequisite checks."""
        return self._execute(
            ["doctor", self.recipe_path.relative_to(self.workspace).as_posix(), "--json"],
            timeout_seconds=timeout_seconds,
        )

    def run(
        self,
        experiment_id: str,
        *,
        timeout_seconds: float | None = None,
        resume: bool = False,
    ) -> ArsiResult:
        """Run a bounded ARSI experiment with a caller-provided stable ID."""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", experiment_id):
            raise ValueError("experiment_id contains unsupported characters")
        args = [
            "run",
            self.recipe_path.relative_to(self.workspace).as_posix(),
            "--id",
            experiment_id,
        ]
        if resume:
            args.append("--resume")
        return self._execute(args, timeout_seconds=timeout_seconds)

    def show(
        self,
        experiment_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> ArsiResult:
        """Read an existing ARSI experiment record without replaying it."""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", experiment_id):
            raise ValueError("experiment_id contains unsupported characters")
        return self._execute(["show", experiment_id], timeout_seconds=timeout_seconds)

    def _workspace_path(self, value: str | Path, label: str) -> Path:
        candidate = Path(value)
        if candidate.is_absolute():
            raise ValueError(f"{label} must be relative to the ARSI workspace")
        resolved = (self.workspace / candidate).resolve(strict=True)
        if not resolved.is_relative_to(self.workspace):
            raise ValueError(f"{label} must remain inside the ARSI workspace")
        return resolved

    def _execute(
        self,
        args: Sequence[str],
        *,
        timeout_seconds: float | None,
    ) -> ArsiResult:
        timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise TypeError("timeout_seconds must be a number")
        if not math.isfinite(timeout) or not 0 < timeout <= 86_400:
            raise ValueError("timeout_seconds must be between 0 and 86400")

        command = [*self.command, *args]
        for plugin_dir in self.plugin_dirs:
            command.extend(["--plugin-dir", plugin_dir.relative_to(self.workspace).as_posix()])

        env = os.environ.copy()
        for key, value in self.environment.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value

        try:
            completed = subprocess.run(
                command,
                cwd=self.workspace,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=float(timeout),
                check=False,
                shell=False,
            )
        except FileNotFoundError as exc:
            raise ArsiUnavailableError(
                f"ARSI executable not found: {self.command[0]}"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ArsiTimeoutError(
                f"ARSI command exceeded {timeout:g} seconds"
            ) from exc
        except OSError as exc:
            raise ArsiUnavailableError(f"Unable to start ARSI: {exc}") from exc

        output_size = len(completed.stdout.encode("utf-8")) + len(
            completed.stderr.encode("utf-8")
        )
        if output_size > self.max_output_bytes:
            raise ArsiProtocolError(
                f"ARSI output exceeded the {self.max_output_bytes}-byte limit"
            )
        if completed.returncode != 0:
            raise ArsiCommandError(command, completed.returncode, completed.stderr)

        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ArsiProtocolError(
                "ARSI did not return valid JSON; use a non-interactive CLI invocation"
            ) from exc
        if not isinstance(payload, dict):
            raise ArsiProtocolError("ARSI JSON response must be an object")

        return ArsiResult(
            command=tuple(command),
            returncode=completed.returncode,
            payload=payload,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )
