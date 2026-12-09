from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from opmf.integrations.arsi_bridge import (
    ArsiClient,
    ArsiCommandError,
    ArsiProtocolError,
    ArsiTimeoutError,
    ArsiUnavailableError,
)


def make_client(tmp_path: Path, **kwargs: object) -> ArsiClient:
    (tmp_path / "recipe.yaml").write_text(
        "schemaVersion: rsi.recipe/v1\n", encoding="utf-8"
    )
    (tmp_path / "extensions").mkdir(exist_ok=True)
    return ArsiClient(
        workspace=tmp_path,
        recipe_path="recipe.yaml",
        command=("node", "/opt/arsi/main.js"),
        plugin_dirs=("extensions",),
        **kwargs,
    )


def test_doctor_uses_fixed_workspace_json_mode_and_plugin_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(tmp_path)
    seen: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs: object) -> SimpleNamespace:
        seen["command"] = command
        seen.update(kwargs)
        return SimpleNamespace(
            returncode=0, stdout='{"recipeId":"demo","checks":[]}', stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = client.doctor()

    assert result.payload == {"recipeId": "demo", "checks": []}
    assert seen["command"] == [
        "node",
        "/opt/arsi/main.js",
        "doctor",
        "recipe.yaml",
        "--json",
        "--plugin-dir",
        "extensions",
    ]
    assert seen["cwd"] == tmp_path.resolve()
    assert seen["shell"] is False
    assert seen["timeout"] == 300.0


def test_run_and_show_are_separate_non_shell_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(tmp_path)
    calls: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append(command)
        payload = {"id": "run-1", "status": "succeeded"}
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    run = client.run("run-1", timeout_seconds=45)
    shown = client.show("run-1")

    assert run.status == "succeeded"
    assert shown.payload["id"] == "run-1"
    assert calls[0][:6] == [
        "node",
        "/opt/arsi/main.js",
        "run",
        "recipe.yaml",
        "--id",
        "run-1",
    ]
    assert calls[1][2:4] == ["show", "run-1"]
    assert calls[1][-2:] == ["--plugin-dir", "extensions"]


def test_resume_requires_explicit_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(tmp_path)
    seen: list[str] = []

    def fake_run(command: list[str], **kwargs: object) -> SimpleNamespace:
        seen.extend(command)
        return SimpleNamespace(returncode=0, stdout='{"status":"succeeded"}', stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    client.run("run-2", resume=True)

    assert "--resume" in seen


@pytest.mark.parametrize("experiment_id", ["", "../escape", "space id", "x" * 129])
def test_experiment_ids_are_validated(tmp_path: Path, experiment_id: str) -> None:
    client = make_client(tmp_path)
    with pytest.raises(ValueError, match="experiment_id"):
        client.show(experiment_id)


def test_recipe_and_plugins_must_stay_inside_workspace(tmp_path: Path) -> None:
    outside = tmp_path / "outside-recipe.yaml"
    outside.write_text("test", encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(ValueError, match="inside"):
        ArsiClient(
            workspace=workspace,
            recipe_path="../outside-recipe.yaml",
        )


def test_timeout_is_reported_without_replaying_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(tmp_path)

    def fake_run(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ArsiTimeoutError):
        client.run("timed-run", timeout_seconds=1)


def test_missing_cli_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(tmp_path)

    def fake_run(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError("missing")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ArsiUnavailableError):
        client.doctor()


def test_nonzero_exit_is_not_treated_as_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(tmp_path)

    def fake_run(*args: object, **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=2, stdout="", stderr="bad recipe")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ArsiCommandError, match="bad recipe"):
        client.doctor()


def test_invalid_or_oversized_json_output_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(tmp_path, max_output_bytes=10)

    def fake_run(*args: object, **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(
            returncode=0, stdout='{"payload":"too long"}', stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ArsiProtocolError, match="output exceeded"):
        client.doctor()


def test_environment_overrides_are_applied_without_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(
        tmp_path, environment={"MODEL_API_KEY": "test-key", "REMOVE_ME": None}
    )
    seen: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs: object) -> SimpleNamespace:
        seen["env"] = kwargs["env"]
        return SimpleNamespace(returncode=0, stdout='{"ok":true}', stderr="")

    monkeypatch.setenv("REMOVE_ME", "parent-value")
    monkeypatch.setattr(subprocess, "run", fake_run)
    client.doctor()

    env = seen["env"]
    assert env["MODEL_API_KEY"] == "test-key"
    assert "REMOVE_ME" not in env
