from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from opmf.products import (
    ProductBuildFactory,
    ProductRecoveryRequiredError,
    ProductRequestConflictError,
    ProductSpec,
)


class PassingValidator:
    def __init__(self) -> None:
        self.calls = 0

    def validate(self, workspace: Path) -> dict[str, object]:
        self.calls += 1
        assert (workspace / "bot.py").is_file()
        assert (workspace / "tests" / "test_bot.py").is_file()
        return {
            "status": "passed",
            "engine": "test-double",
            "tests": 7,
        }


def make_spec(**updates: str) -> ProductSpec:
    values = {
        "request_id": "7e47e8f4-c486-42c6-9eb3-3cd1e7a65a91",
        "product_type": "telegram.ai_support",
        "project_name": "store_support_bot",
        "display_name": "Store Support",
        "description": "Customer support assistant.",
    }
    values.update(updates)
    return ProductSpec(**values)


def test_product_spec_rejects_secrets_and_unsafe_names() -> None:
    with pytest.raises(ValueError, match="exactly"):
        ProductSpec.from_mapping(
            {
                **make_spec().to_dict(),
                "LLM_API_KEY": "not-allowed",
            }
        )
    with pytest.raises(ValueError, match="project_name"):
        make_spec(project_name="../outside")


def test_factory_builds_checksummed_release_and_reuses_it(
    tmp_path: Path,
) -> None:
    validator = PassingValidator()
    factory = ProductBuildFactory(tmp_path / "releases", validator=validator)
    spec = make_spec()

    first = factory.build(spec)
    second = factory.build(spec)

    assert first.reused_existing is False
    assert second.reused_existing is True
    assert validator.calls == 1
    assert hashlib.sha256(Path(first.archive_path).read_bytes()).hexdigest() == (
        first.archive_sha256
    )
    with zipfile.ZipFile(first.archive_path) as archive:
        assert archive.testzip() is None
        assert "store_support_bot/bot.py" in archive.namelist()
        assert "store_support_bot/.env.example" in archive.namelist()
    manifest = json.loads(
        (Path(first.project_directory) / "opmf-product.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["request_sha256"] == spec.fingerprint


def test_same_request_id_with_different_metadata_is_rejected(
    tmp_path: Path,
) -> None:
    factory = ProductBuildFactory(tmp_path, validator=PassingValidator())
    factory.build(make_spec())
    with pytest.raises(ProductRequestConflictError):
        factory.build(make_spec(display_name="Another business"))


def test_incomplete_release_requires_inspection(tmp_path: Path) -> None:
    spec = make_spec()
    (tmp_path / spec.request_id).mkdir()
    factory = ProductBuildFactory(tmp_path, validator=PassingValidator())

    with pytest.raises(ProductRecoveryRequiredError):
        factory.build(spec)


def test_corrupt_release_report_requires_inspection(tmp_path: Path) -> None:
    factory = ProductBuildFactory(tmp_path, validator=PassingValidator())
    result = factory.build(make_spec())
    report_path = Path(result.archive_path).parent / "release-report.json"
    report_path.write_text("[]", encoding="utf-8")

    with pytest.raises(ProductRecoveryRequiredError):
        factory.build(make_spec())



def test_instagram_template_is_registered_and_packaged(tmp_path: Path) -> None:
    validator = PassingValidator()
    factory = ProductBuildFactory(tmp_path, validator=validator)
    spec = ProductSpec(
        request_id="0c9f88ee-07fc-4d1e-9a77-bf0b1d3ce931",
        product_type="instagram.dm_support",
        project_name="instagram_support_bot",
        display_name="Instagram Support",
        description="Official Instagram DM support template.",
    )

    result = factory.build(spec)

    assert result.product_type == "instagram.dm_support"
    assert result.reused_existing is False
    with zipfile.ZipFile(result.archive_path) as archive:
        names = set(archive.namelist())
    assert "instagram_support_bot/bot.py" in names
    assert "instagram_support_bot/.env.example" in names
    assert "instagram_support_bot/Dockerfile" in names
    assert "instagram_support_bot/tests/test_bot.py" in names


def test_registry_rejects_unregistered_product_type() -> None:
    with pytest.raises(ValueError, match="unsupported product_type"):
        ProductSpec(
            request_id="0c9f88ee-07fc-4d1e-9a77-bf0b1d3ce931",
            product_type="instagram.scrape_private_accounts",
            project_name="unsafe_bot",
            display_name="Unsafe",
            description="",
        )
