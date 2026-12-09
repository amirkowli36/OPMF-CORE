from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from opmf.products import DockerProductValidator, ProductBuildFactory, ProductSpec

pytestmark = pytest.mark.skipif(
    shutil.which("docker") is None
    or os.environ.get("OPMF_RUN_DOCKER_PRODUCT_TESTS") != "1",
    reason="run only in the dedicated Docker product integration job",
)


def _build_and_check(
    project_directory: str,
    image_tag: str,
    environment: list[str],
) -> None:
    built = subprocess.run(
        [
            "docker",
            "build",
            "--pull=false",
            "--tag",
            image_tag,
            project_directory,
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert built.returncode == 0, built.stderr[-4000:]

    try:
        checked = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network=none",
                "--entrypoint",
                "python",
                *environment,
                image_tag,
                "-I",
                "/app/bot.py",
                "--check-config",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert checked.returncode == 0, checked.stderr[-2000:]
        assert "Configuration is valid." in checked.stdout
    finally:
        subprocess.run(
            ["docker", "image", "rm", "--force", image_tag],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )


def test_generated_customer_products_pass_sandbox_and_docker_build(
    tmp_path: Path,
) -> None:
    factory = ProductBuildFactory(
        tmp_path / "releases",
        validator=DockerProductValidator(
            image="python:3.12-slim",
            timeout_seconds=120,
        ),
    )
    products = [
        (
            ProductSpec(
                request_id=str(uuid4()),
                product_type="telegram.ai_support",
                project_name="example_support_bot",
                display_name="Example Support",
                description="Telegram support smoke test.",
            ),
            [
                "--env",
                "TELEGRAM_BOT_TOKEN=test-token",
                "--env",
                "LLM_API_KEY=test-key",
                "--env",
                "LLM_BASE_URL=https://provider.example/v1",
                "--env",
                "LLM_MODEL=test-model",
            ],
        ),
        (
            ProductSpec(
                request_id=str(uuid4()),
                product_type="instagram.dm_support",
                project_name="example_instagram_support",
                display_name="Example Instagram Support",
                description="Instagram DM support smoke test.",
            ),
            [
                "--env",
                "META_INSTAGRAM_ACCESS_TOKEN=test-instagram-token",
                "--env",
                "META_INSTAGRAM_ACCOUNT_ID=17840000000000001",
                "--env",
                "META_APP_SECRET=test-app-secret",
                "--env",
                "META_WEBHOOK_VERIFY_TOKEN=test-verify-token-at-least-16",
                "--env",
                "LLM_API_KEY=test-key",
                "--env",
                "LLM_BASE_URL=https://provider.example/v1",
                "--env",
                "LLM_MODEL=test-model",
            ],
        ),
    ]

    for spec, environment in products:
        result = factory.build(spec)
        assert result.validation["status"] == "passed"
        assert result.validation["engine"] == "docker"
        assert Path(result.archive_path).is_file()
        assert len(result.archive_sha256) == 64
        image_tag = f"opmf-product-test:{spec.request_id[:8]}"
        _build_and_check(result.project_directory, image_tag, environment)
