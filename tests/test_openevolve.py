from __future__ import annotations

import importlib.util
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from opmf.integrations.openevolve import (
    OpenEvolveClient,
    OpenEvolveEvaluationError,
    OpenEvolveSandboxEvaluator,
)
from opmf.sandbox import DockerSandboxRunner, SandboxConfig, SandboxResult


class FakeRunner:
    def __init__(self, result: SandboxResult | None = None) -> None:
        self.result = result or SandboxResult(
            command=("python",),
            return_code=0,
            stdout='{"metrics":{"combined_score":0.91,"runtime":0.12}}',
            stderr="",
            timed_out=False,
            duration_seconds=0.1,
        )
        self.config = SandboxConfig(timeout_seconds=30)
        self.calls: list[tuple[tuple[str, ...], Path]] = []

    def run(self, command: tuple[str, ...], workspace: Path) -> SandboxResult:
        self.calls.append((command, workspace))
        assert stat.S_IMODE(workspace.stat().st_mode) == 0o755
        assert (workspace / "candidate.py").is_file()
        assert (workspace / "opmf_eval_worker.py").is_file()
        assert (workspace / "evaluation" / "evaluator.py").is_file()
        assert not (workspace / "evaluation" / ".env").exists()
        self.fixture_content = (
            workspace / "evaluation" / "fixtures" / "case.txt"
        ).read_text(encoding="utf-8")
        return self.result


def make_bundle(tmp_path: Path) -> tuple[Path, Path]:
    bundle = tmp_path / "evaluation"
    bundle.mkdir()
    evaluator = bundle / "evaluator.py"
    evaluator.write_text(
        "def evaluate(program_path):\n"
        "    return {'combined_score': 0.8}\n",
        encoding="utf-8",
    )
    (bundle / ".env").write_text("API_KEY=never-copy", encoding="utf-8")
    (bundle / "fixtures").mkdir()
    (bundle / "fixtures" / "case.txt").write_text("fixture", encoding="utf-8")
    return bundle, evaluator


def test_sandbox_evaluator_copies_bundle_and_returns_metrics(tmp_path: Path) -> None:
    bundle, _ = make_bundle(tmp_path)
    candidate = tmp_path / "candidate.py"
    candidate.write_text("def run(): return 1\n", encoding="utf-8")
    runner = FakeRunner()

    evaluator = OpenEvolveSandboxEvaluator(
        evaluation_bundle=bundle,
        evaluator_file="evaluator.py",
        runner=runner,  # type: ignore[arg-type]
    )
    result = evaluator.evaluate(candidate)

    assert result == {"combined_score": 0.91, "runtime": 0.12}
    command, _workspace = runner.calls[0]
    assert command[0:2] == ("python", "-I")
    assert command[-2:] == ("--bundle-root", "/workspace/evaluation")
    assert runner.fixture_content == "fixture"


def test_sandbox_evaluator_rejects_bundle_symlinks(tmp_path: Path) -> None:
    bundle, _ = make_bundle(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (bundle / "escape.txt").symlink_to(outside)

    evaluator = OpenEvolveSandboxEvaluator(
        evaluation_bundle=bundle,
        evaluator_file="evaluator.py",
        runner=FakeRunner(),  # type: ignore[arg-type]
    )
    candidate = tmp_path / "candidate.py"
    candidate.write_text("pass\n", encoding="utf-8")

    with pytest.raises(ValueError, match="symlinks"):
        evaluator.evaluate(candidate)


def test_sandbox_evaluator_rejects_env_files_and_bundle_escape(tmp_path: Path) -> None:
    bundle, _ = make_bundle(tmp_path)

    with pytest.raises(ValueError, match="inside"):
        OpenEvolveSandboxEvaluator(
            evaluation_bundle=bundle,
            evaluator_file="../outside.py",
            runner=FakeRunner(),  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("sandbox_result", "message"),
    [
        (
            SandboxResult(("python",), 1, "", "candidate failed", False, 0.1),
            "exited with code 1",
        ),
        (
            SandboxResult(("python",), None, "", "", True, 30.0),
            "timeout",
        ),
        (
            SandboxResult(("python",), 0, "not json", "", False, 0.1),
            "invalid JSON",
        ),
        (
            SandboxResult(("python",), 0, '{"metrics":{}}', "", False, 0.1),
            "empty or invalid metrics",
        ),
        (
            SandboxResult(("python",), 0, '{"metrics":{"score":NaN}}', "", False, 0.1),
            "invalid JSON",
        ),
    ],
)
def test_sandbox_evaluator_rejects_failed_or_invalid_results(
    tmp_path: Path,
    sandbox_result: SandboxResult,
    message: str,
) -> None:
    bundle, _ = make_bundle(tmp_path)
    candidate = tmp_path / "candidate.py"
    candidate.write_text("pass\n", encoding="utf-8")
    evaluator = OpenEvolveSandboxEvaluator(
        evaluation_bundle=bundle,
        evaluator_file="evaluator.py",
        runner=FakeRunner(sandbox_result),  # type: ignore[arg-type]
    )

    with pytest.raises(OpenEvolveEvaluationError, match=message):
        evaluator.evaluate(candidate)


def test_openevolve_optional_package_is_importable_when_installed() -> None:
    if importlib.util.find_spec("openevolve") is None:
        pytest.skip("OpenEvolve optional dependency is not installed")

    from openevolve.api import run_evolution
    from openevolve.config import load_config

    assert callable(run_evolution)
    assert callable(load_config)


def test_openevolve_client_passes_bounded_config_and_persists_best_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("openevolve")
    import openevolve.api
    import openevolve.config

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "initial.py").write_text("def solve(): return 1\n", encoding="utf-8")
    (workspace / "config.yaml").write_text("llm: {}\n", encoding="utf-8")
    make_bundle(workspace)

    fake_config = SimpleNamespace(
        llm=SimpleNamespace(models=[object()]),
        evaluator=SimpleNamespace(timeout=10),
    )
    monkeypatch.setattr(openevolve.config, "load_config", lambda _: fake_config)

    captured: dict[str, Any] = {}

    def fake_run_evolution(**kwargs: Any) -> Any:
        captured.update(kwargs)
        generated_candidate = Path(kwargs["output_dir"]) / "candidate_from_engine.py"
        generated_candidate.write_text("def solve(): return 2\n", encoding="utf-8")
        metrics = kwargs["evaluator"].evaluate(str(generated_candidate))
        assert metrics["combined_score"] == 0.91
        return SimpleNamespace(
            best_program=object(),
            best_code="def solve(): return 2\n",
            best_score=0.93,
            metrics={"combined_score": 0.93},
        )

    monkeypatch.setattr(openevolve.api, "run_evolution", fake_run_evolution)
    runner = FakeRunner()
    client = OpenEvolveClient(workspace=workspace, runner=runner)  # type: ignore[arg-type]

    result = client.run(
        initial_program="initial.py",
        evaluation_bundle="evaluation",
        evaluator_file="evaluator.py",
        config_file="config.yaml",
        iterations=5,
        run_id="unit-run-1",
    )

    assert result.run_id == "unit-run-1"
    assert result.best_score == 0.93
    assert result.metrics == {"combined_score": 0.93}
    assert Path(result.best_code_path or "").read_text() == "def solve(): return 2\n"
    assert len(result.best_code_sha256 or "") == 64
    assert fake_config.evaluator.timeout >= 35
    assert captured["iterations"] == 5
    assert captured["cleanup"] is True
    assert captured["output_dir"].endswith("openevolve-runs/unit-run-1")


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"iterations": 0}, ValueError),
        ({"iterations": True}, TypeError),
        ({"run_id": "../escape"}, ValueError),
    ],
)
def test_openevolve_client_rejects_invalid_run_limits(
    tmp_path: Path,
    kwargs: dict[str, object],
    error: type[Exception],
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = OpenEvolveClient(workspace=workspace, runner=FakeRunner())  # type: ignore[arg-type]

    with pytest.raises(error):
        client.run(
            initial_program="missing.py",
            evaluation_bundle="missing",
            evaluator_file="evaluator.py",
            config_file="missing.yaml",
            iterations=kwargs.get("iterations", 1),  # type: ignore[arg-type]
            run_id=kwargs.get("run_id"),  # type: ignore[arg-type]
        )


@pytest.mark.skipif(
    not os.environ.get("OPMF_TEST_DOCKER_IMAGE"),
    reason="real Docker evaluator image is not configured",
)
def test_candidate_and_evaluator_really_run_inside_docker(tmp_path: Path) -> None:
    bundle = tmp_path / "evaluation"
    bundle.mkdir()
    (bundle / "evaluator.py").write_text(
        "import json\n"
        "import subprocess\n"
        "import sys\n"
        "def evaluate(program_path):\n"
        "    completed = subprocess.run(\n"
        "        [sys.executable, '-I', program_path],\n"
        "        capture_output=True, text=True, timeout=5, check=True,\n"
        "        stdin=subprocess.DEVNULL, close_fds=True,\n"
        "        env={'PYTHONDONTWRITEBYTECODE': '1'},\n"
        "    )\n"
        "    observed = json.loads(completed.stdout)\n"
        "    return {'combined_score': 1.0 if observed.get('answer') == 42 else 0.0}\n",
        encoding="utf-8",
    )
    candidate = tmp_path / "candidate.py"
    candidate.write_text(
        "import json\nprint(json.dumps({'answer': 42}))\n",
        encoding="utf-8",
    )

    runner = DockerSandboxRunner(
        SandboxConfig(
            image=os.environ["OPMF_TEST_DOCKER_IMAGE"],
            timeout_seconds=30,
            memory_limit="512m",
            cpu_limit=1.0,
            pids_limit=32,
        )
    )
    evaluator = OpenEvolveSandboxEvaluator(
        evaluation_bundle=bundle,
        evaluator_file="evaluator.py",
        runner=runner,
    )

    assert evaluator.evaluate(candidate) == {"combined_score": 1.0}
