from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from opmf.sandbox import (
    DockerSandboxRunner,
    SandboxConfig,
    SandboxUnavailableError,
)


def test_docker_command_enforces_isolation_and_resource_limits(tmp_path: Path) -> None:
    runner = DockerSandboxRunner()
    command = runner.build_command(["python", "-I", "candidate.py"], tmp_path)

    assert "--network=none" in command
    assert "--read-only" in command
    assert "--cap-drop=ALL" in command
    assert "--security-opt=no-new-privileges:true" in command
    assert "--memory" in command
    assert "--cpus" in command
    assert "--pids-limit" in command
    assert "--pull=never" in command
    assert any(part.endswith(",readonly") for part in command)
    assert command[-3:] == ["python", "-I", "candidate.py"]


def test_command_rejects_shell_string_and_empty_arguments(tmp_path: Path) -> None:
    runner = DockerSandboxRunner()

    with pytest.raises(TypeError):
        runner.build_command("python candidate.py", tmp_path)

    with pytest.raises(ValueError, match="empty"):
        runner.build_command([], tmp_path)

    with pytest.raises(ValueError, match="NUL"):
        runner.build_command(["python", "bad\x00.py"], tmp_path)


def test_workspace_must_exist_and_be_a_directory(tmp_path: Path) -> None:
    runner = DockerSandboxRunner()

    with pytest.raises(FileNotFoundError):
        runner.build_command(["python", "-V"], tmp_path / "missing")

    file_path = tmp_path / "file.txt"
    file_path.write_text("data", encoding="utf-8")
    with pytest.raises(ValueError, match="directory"):
        runner.build_command(["python", "-V"], file_path)

    comma_path = tmp_path / "unsafe,path"
    comma_path.mkdir()
    with pytest.raises(ValueError, match="commas"):
        runner.build_command(["python", "-V"], comma_path)


def test_workspace_cannot_be_a_filesystem_root() -> None:
    runner = DockerSandboxRunner()

    with pytest.raises(ValueError, match="filesystem root"):
        runner.build_command(["python", "-V"], Path("/"))


def test_config_rejects_unsafe_or_invalid_limits() -> None:
    with pytest.raises(ValueError, match="image"):
        SandboxConfig(image="python:latest;touch /tmp/pwned")

    with pytest.raises(ValueError, match="timeout"):
        SandboxConfig(timeout_seconds=0)

    with pytest.raises(ValueError, match="pids_limit"):
        SandboxConfig(pids_limit=0)


def test_runner_never_falls_back_to_host_when_docker_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("opmf.sandbox.runner.shutil.which", lambda _: None)
    runner = DockerSandboxRunner()

    with pytest.raises(SandboxUnavailableError, match="refusing to run code"):
        runner.run(["python", "-V"], tmp_path)


def test_runner_returns_container_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("opmf.sandbox.runner.shutil.which", lambda _: "/usr/bin/docker")

    def fake_run(argv, **kwargs):
        assert argv[0] == "/usr/bin/docker"
        assert kwargs["timeout"] == 10.0
        return subprocess.CompletedProcess(argv, 0, "safe output", "")

    monkeypatch.setattr("opmf.sandbox.runner.subprocess.run", fake_run)
    result = DockerSandboxRunner().run(["python", "-V"], tmp_path)

    assert result.return_code == 0
    assert result.stdout == "safe output"
    assert result.stderr == ""
    assert result.timed_out is False


def test_runner_reports_timeout_without_host_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("opmf.sandbox.runner.shutil.which", lambda _: "/usr/bin/docker")

    def fake_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=kwargs["timeout"], output=b"partial")

    monkeypatch.setattr("opmf.sandbox.runner.subprocess.run", fake_run)
    result = DockerSandboxRunner().run(["python", "slow.py"], tmp_path)

    assert result.timed_out is True
    assert result.return_code is None
    assert result.stdout == "partial"


def test_runner_truncates_returned_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("opmf.sandbox.runner.shutil.which", lambda _: "/usr/bin/docker")

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, "x" * 100, "")

    monkeypatch.setattr("opmf.sandbox.runner.subprocess.run", fake_run)
    runner = DockerSandboxRunner(SandboxConfig(max_output_chars=40))
    result = runner.run(["python", "-V"], tmp_path)

    assert len(result.stdout) <= 40
    assert result.stdout.endswith("...[output truncated]")


def test_runner_surfaces_docker_start_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("opmf.sandbox.runner.shutil.which", lambda _: "/usr/bin/docker")

    def fake_run(argv, **kwargs):
        raise OSError("daemon unavailable")

    monkeypatch.setattr("opmf.sandbox.runner.subprocess.run", fake_run)
    with pytest.raises(SandboxUnavailableError, match="refusing host execution"):
        DockerSandboxRunner().run(["python", "-V"], tmp_path)
