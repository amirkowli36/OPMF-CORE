"""Docker-backed runner for explicitly requested untrusted workloads.

This is a defense-in-depth boundary, not a claim that containers are a perfect
security boundary. Use a hardened, dedicated Docker host for hostile workloads.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from opmf.sandbox.config import SandboxConfig


class SandboxError(RuntimeError):
    """Base exception for sandbox execution failures."""


class SandboxUnavailableError(SandboxError):
    """Raised when Docker or its daemon is unavailable."""


@dataclass(frozen=True, slots=True)
class SandboxResult:
    """Observable result of one container execution."""

    command: tuple[str, ...]
    return_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_seconds: float


class DockerSandboxRunner:
    """Execute a command in a resource-limited, no-network Docker container.

    The workspace is mounted read-only. The container root filesystem is
    read-only, with only a small no-exec /tmp available for temporary files.
    Candidate code is never executed on the host.
    """

    def __init__(self, config: SandboxConfig | None = None) -> None:
        self.config = config or SandboxConfig()

    def build_command(
        self,
        command: Sequence[str],
        workspace: str | Path,
    ) -> list[str]:
        """Build a Docker argv list without invoking a shell."""
        if isinstance(command, (str, bytes)) or not isinstance(command, Sequence):
            raise TypeError("command must be a sequence of argument strings")
        if not command:
            raise ValueError("command cannot be empty")
        if any(
            not isinstance(part, str) or not part or "\x00" in part
            for part in command
        ):
            raise ValueError("command arguments must be non-empty strings without NUL")

        workspace_path = Path(workspace).expanduser().resolve(strict=True)
        if not workspace_path.is_dir():
            raise ValueError("workspace must be an existing directory")
        if workspace_path == Path(workspace_path.anchor):
            raise ValueError("workspace cannot be a filesystem root")
        if "," in str(workspace_path):
            raise ValueError("workspace path cannot contain commas")

        config = self.config
        return [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--pids-limit",
            str(config.pids_limit),
            "--memory",
            config.memory_limit,
            "--cpus",
            str(config.cpu_limit),
            "--ulimit",
            "nofile=64:64",
            "--ulimit",
            "fsize=1048576:1048576",
            "--tmpfs",
            f"/tmp:rw,noexec,nosuid,nodev,size={config.tmpfs_size}",
            "--mount",
            f"type=bind,src={workspace_path},dst=/workspace,readonly",
            "--workdir",
            "/workspace",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
            config.image,
            *command,
        ]

    def run(
        self,
        command: Sequence[str],
        workspace: str | Path,
    ) -> SandboxResult:
        """Run an argv command inside Docker; never falls back to host execution."""
        docker_path = shutil.which("docker")
        if docker_path is None:
            raise SandboxUnavailableError(
                "Docker CLI is not installed; refusing to run code on the host."
            )

        argv = self.build_command(command, workspace)
        argv[0] = docker_path
        started = time.monotonic()

        try:
            completed = subprocess.run(
                argv,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.config.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = _decode_output(exc.stdout)
            stderr = _decode_output(exc.stderr)
            return SandboxResult(
                command=tuple(command),
                return_code=None,
                stdout=_truncate(stdout, self.config.max_output_chars),
                stderr=_truncate(stderr, self.config.max_output_chars),
                timed_out=True,
                duration_seconds=time.monotonic() - started,
            )
        except OSError as exc:
            raise SandboxUnavailableError(
                f"Could not start Docker; refusing host execution: {exc}"
            ) from exc

        return SandboxResult(
            command=tuple(command),
            return_code=completed.returncode,
            stdout=_truncate(completed.stdout, self.config.max_output_chars),
            stderr=_truncate(completed.stderr, self.config.max_output_chars),
            timed_out=False,
            duration_seconds=time.monotonic() - started,
        )


def _decode_output(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    suffix = "\n...[output truncated]"
    return value[: max(0, limit - len(suffix))] + suffix
