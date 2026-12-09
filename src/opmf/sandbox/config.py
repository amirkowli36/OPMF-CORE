"""Validated resource and isolation settings for sandbox runs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from math import isfinite


_IMAGE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]*$")


@dataclass(frozen=True, slots=True)
class SandboxConfig:
    """Conservative defaults for a Docker-backed, no-network execution."""

    image: str = "python:3.12-slim"
    timeout_seconds: float = 10.0
    memory_limit: str = "256m"
    cpu_limit: float = 1.0
    pids_limit: int = 64
    tmpfs_size: str = "64m"
    max_output_chars: int = 16_384

    def __post_init__(self) -> None:
        if not isinstance(self.image, str) or not _IMAGE_PATTERN.fullmatch(self.image):
            raise ValueError("image must be a valid Docker image reference")
        if self.image.startswith("-"):
            raise ValueError("image cannot begin with '-'")

        if isinstance(self.timeout_seconds, bool) or not isinstance(
            self.timeout_seconds, (int, float)
        ):
            raise TypeError("timeout_seconds must be numeric")
        timeout = float(self.timeout_seconds)
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout_seconds must be finite and greater than 0")
        object.__setattr__(self, "timeout_seconds", timeout)

        if not isinstance(self.memory_limit, str) or not re.fullmatch(
            r"[1-9][0-9]*(?:k|m|g)", self.memory_limit.lower()
        ):
            raise ValueError("memory_limit must use a positive k, m, or g value")

        if isinstance(self.cpu_limit, bool) or not isinstance(
            self.cpu_limit, (int, float)
        ):
            raise TypeError("cpu_limit must be numeric")
        cpu = float(self.cpu_limit)
        if not isfinite(cpu) or cpu <= 0:
            raise ValueError("cpu_limit must be finite and greater than 0")
        object.__setattr__(self, "cpu_limit", cpu)

        if isinstance(self.pids_limit, bool) or not isinstance(self.pids_limit, int):
            raise TypeError("pids_limit must be an integer")
        if self.pids_limit < 1:
            raise ValueError("pids_limit must be at least 1")

        if not isinstance(self.tmpfs_size, str) or not re.fullmatch(
            r"[1-9][0-9]*(?:k|m|g)", self.tmpfs_size.lower()
        ):
            raise ValueError("tmpfs_size must use a positive k, m, or g value")

        if isinstance(self.max_output_chars, bool) or not isinstance(
            self.max_output_chars, int
        ):
            raise TypeError("max_output_chars must be an integer")
        if self.max_output_chars < 1:
            raise ValueError("max_output_chars must be at least 1")
