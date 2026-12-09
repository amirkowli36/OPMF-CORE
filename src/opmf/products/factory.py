"""Deterministic, validated, and idempotent customer product packaging."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files as resource_files
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from opmf.products.capabilities import CapabilityComposer, CapabilityPlan
from opmf.products.models import ProductSpec
from opmf.products.planner import ProductIntentPlanner, ProductPlan
from opmf.products.registry import get_product_template


class ProductValidationError(RuntimeError):
    """A generated product did not pass its configured validator."""


class ProductRequestConflictError(RuntimeError):
    """A request ID was already used for different product metadata."""


class ProductRecoveryRequiredError(RuntimeError):
    """An incomplete or unverifiable previous release needs inspection."""


class ProductValidator(Protocol):
    def validate(self, workspace: Path) -> Mapping[str, Any]:
        """Run validation for one generated project."""
        ...


@dataclass(frozen=True, slots=True)
class ProductBuildResult:
    request_id: str
    product_type: str
    project_name: str
    project_directory: str
    archive_path: str
    archive_sha256: str
    file_count: int
    validation: Mapping[str, Any]
    capabilities: tuple[str, ...]
    reused_existing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "product_type": self.product_type,
            "project_name": self.project_name,
            "project_directory": self.project_directory,
            "archive_path": self.archive_path,
            "archive_sha256": self.archive_sha256,
            "file_count": self.file_count,
            "validation": dict(self.validation),
            "capabilities": list(self.capabilities),
            "reused_existing": self.reused_existing,
        }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative_path(name: str) -> PurePosixPath:
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
        raise ProductValidationError("template contains an unsafe file path")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ProductValidationError("template contains an unsafe file path")
    return path


def _read_template(package_name: str) -> dict[str, bytes]:
    root = resource_files(package_name)
    collected: dict[str, bytes] = {}
    total_bytes = 0

    def walk(directory: Any, prefix: PurePosixPath) -> None:
        nonlocal total_bytes
        for item in directory.iterdir():
            if item.name in {"__init__.py", "__pycache__"} or item.name.endswith(
                (".pyc", ".pyo")
            ):
                continue

            relative = prefix / item.name
            _safe_relative_path(relative.as_posix())
            if item.is_dir():
                walk(item, relative)
                continue
            if not item.is_file():
                continue

            content = item.read_bytes()
            if len(content) > 2_000_000:
                raise ProductValidationError("template file exceeds 2 MiB")
            total_bytes += len(content)
            if total_bytes > 10_000_000:
                raise ProductValidationError("template exceeds 10 MiB")
            collected[relative.as_posix()] = content

    walk(root, PurePosixPath())
    if not collected:
        raise ProductValidationError("registered product template is empty")
    return collected


def _plan_sha256(spec: ProductSpec, capability_plan: CapabilityPlan) -> str:
    payload = {
        "request_sha256": spec.fingerprint,
        "blueprint": capability_plan.to_dict(),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _json_object(value: Mapping[str, Any], label: str) -> dict[str, Any]:
    try:
        encoded = json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ProductValidationError(f"{label} must be JSON serializable") from exc
    if len(encoded) > 32_768:
        raise ProductValidationError(f"{label} exceeds 32 KiB")
    result = json.loads(encoded)
    if not isinstance(result, dict):
        raise ProductValidationError(f"{label} must be a JSON object")
    return result


class ProductBuildFactory:
    """Build a registered product template and return a checksummed ZIP.

    Template choice, validation runtime, and output directory are host-controlled.
    Customer metadata never becomes a path, command, or executable source fragment.
    """

    def __init__(
        self,
        output_root: str | Path,
        *,
        validator: ProductValidator,
        generator_version: str = "0.1.0",
        capability_composer: CapabilityComposer | None = None,
    ) -> None:
        if validator is None or not callable(getattr(validator, "validate", None)):
            raise ValueError("a sandbox-backed product validator is required")
        if not isinstance(generator_version, str) or not generator_version.strip():
            raise ValueError("generator_version must be a non-empty string")

        root = Path(output_root).expanduser()
        if root.is_symlink():
            raise ValueError("output_root cannot be a symbolic link")
        root.mkdir(parents=True, exist_ok=True)
        self.output_root = root.resolve(strict=True)
        if self.output_root == Path(self.output_root.anchor):
            raise ValueError("output_root cannot be a filesystem root")

        self.validator = validator
        self.generator_version = generator_version
        self.capability_composer = capability_composer or CapabilityComposer()
        self.intent_planner = ProductIntentPlanner(self.capability_composer)

    def build(self, spec: ProductSpec) -> ProductBuildResult:
        if not isinstance(spec, ProductSpec):
            raise TypeError("spec must be a ProductSpec")
        capability_plan = self.capability_composer.compose(spec.product_type)
        return self._build(spec, capability_plan)

    def build_from_request(
        self,
        request_text: str,
        *,
        request_id: str | None = None,
        project_name: str | None = None,
        display_name: str | None = None,
        requested_capabilities: tuple[str, ...] = (),
    ) -> ProductBuildResult:
        """Resolve a natural-language request, compose its bundle, and build it."""
        plan = self.intent_planner.plan(
            request_text,
            request_id=request_id,
            project_name=project_name,
            display_name=display_name,
            requested_capabilities=requested_capabilities,
        )
        return self.build_plan(plan)

    def build_plan(self, plan: ProductPlan) -> ProductBuildResult:
        """Build a planner result after revalidating it against host registries."""
        if not isinstance(plan, ProductPlan):
            raise TypeError("plan must be a ProductPlan")
        if not isinstance(plan.spec, ProductSpec):
            raise TypeError("plan.spec must be a ProductSpec")
        expected = self.capability_composer.compose(
            plan.spec.product_type,
            requested=plan.capability_plan.capability_ids,
        )
        if expected != plan.capability_plan:
            raise ValueError("product plan does not match the host capability registry")
        return self._build(plan.spec, expected)

    def _build(
        self,
        spec: ProductSpec,
        capability_plan: CapabilityPlan,
    ) -> ProductBuildResult:
        template = get_product_template(spec.product_type)
        final_dir = self.output_root / spec.request_id
        if final_dir.is_symlink():
            raise ProductRecoveryRequiredError(
                "release directory cannot be a symbolic link"
            )
        if final_dir.exists():
            return self._reuse_existing(spec, final_dir, capability_plan)

        stage_dir = Path(
            tempfile.mkdtemp(
                prefix=f".opmf-{spec.request_id}-",
                dir=self.output_root,
            )
        )
        try:
            project_dir = stage_dir / spec.project_name
            project_dir.mkdir()
            template_files = _read_template(template.package_name)

            for name, content in sorted(template_files.items()):
                relative = _safe_relative_path(name)
                target = project_dir.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)

            capability_manifest_path = project_dir / "opmf-capabilities.json"
            capability_manifest_path.write_text(
                json.dumps(
                    capability_plan.to_dict(),
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )

            validation = _json_object(
                self.validator.validate(project_dir),
                "validation report",
            )
            if validation.get("status") != "passed":
                raise ProductValidationError(
                    "product validator did not report status=passed"
                )

            file_records = []
            for path in sorted(
                item for item in project_dir.rglob("*") if item.is_file()
            ):
                relative = path.relative_to(project_dir).as_posix()
                file_records.append(
                    {
                        "path": relative,
                        "size_bytes": path.stat().st_size,
                        "sha256": _sha256_file(path),
                    }
                )

            manifest = {
                "schema_version": 1,
                "request_id": spec.request_id,
                "product_type": spec.product_type,
                "project_name": spec.project_name,
                "display_name": spec.display_name,
                "description": spec.description,
                "request_sha256": spec.fingerprint,
                "generator_version": self.generator_version,
                "template_version": template.version,
                "capability_profile": capability_plan.profile_id,
                "capabilities": list(capability_plan.capability_ids),
                "created_at": datetime.now(UTC).isoformat(),
                "files": file_records,
                "validation": validation,
            }
            manifest_path = project_dir / "opmf-product.json"
            manifest_path.write_text(
                json.dumps(
                    manifest,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )

            archive_path = stage_dir / "release.zip"
            with zipfile.ZipFile(
                archive_path,
                mode="w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            ) as archive:
                for path in sorted(
                    item for item in project_dir.rglob("*") if item.is_file()
                ):
                    relative = (
                        PurePosixPath(spec.project_name)
                        / path.relative_to(project_dir).as_posix()
                    )
                    archive.write(path, relative.as_posix())

            with zipfile.ZipFile(archive_path, mode="r") as check:
                if check.testzip() is not None:
                    raise ProductValidationError(
                        "generated release ZIP failed integrity check"
                    )

            report = {
                "schema_version": 1,
                "request_sha256": spec.fingerprint,
                "archive_sha256": _sha256_file(archive_path),
                "file_count": len(file_records) + 1,
                "validation": validation,
                "capability_profile": capability_plan.profile_id,
                "capabilities": list(capability_plan.capability_ids),
                "plan_sha256": _plan_sha256(spec, capability_plan),
                "project_name": spec.project_name,
                "product_type": spec.product_type,
                "generator_version": self.generator_version,
            }
            (stage_dir / "release-report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )

            try:
                os.replace(stage_dir, final_dir)
            except OSError:
                if not final_dir.exists() and not final_dir.is_symlink():
                    raise
                shutil.rmtree(stage_dir, ignore_errors=True)
                return self._reuse_existing(spec, final_dir, capability_plan)
        except Exception:
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise

        return self._result(spec, final_dir, report, reused=False)

    def _reuse_existing(
        self,
        spec: ProductSpec,
        final_dir: Path,
        capability_plan: CapabilityPlan,
    ) -> ProductBuildResult:
        report_path = final_dir / "release-report.json"
        archive_path = final_dir / "release.zip"
        if (
            final_dir.is_symlink()
            or report_path.is_symlink()
            or archive_path.is_symlink()
            or not report_path.is_file()
            or not archive_path.is_file()
        ):
            raise ProductRecoveryRequiredError(
                "incomplete or symlinked release requires inspection"
            )

        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ProductRecoveryRequiredError(
                "release report is unreadable"
            ) from exc

        if not isinstance(report, dict) or report.get("schema_version") != 1:
            raise ProductRecoveryRequiredError(
                "release report has an unsupported structure"
            )
        if report.get("request_sha256") != spec.fingerprint:
            raise ProductRequestConflictError(
                "request ID already belongs to different product metadata"
            )
        if report.get("plan_sha256") != _plan_sha256(spec, capability_plan):
            raise ProductRequestConflictError(
                "request ID already belongs to a different product blueprint "
                "or capability set"
            )

        digest = report.get("archive_sha256")
        file_count = report.get("file_count")
        validation = report.get("validation")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
            or isinstance(file_count, bool)
            or not isinstance(file_count, int)
            or file_count < 1
            or not isinstance(validation, dict)
            or validation.get("status") != "passed"
            or report.get("project_name") != spec.project_name
            or report.get("product_type") != spec.product_type
            or report.get("capability_profile") != capability_plan.profile_id
            or report.get("capabilities") != list(capability_plan.capability_ids)
        ):
            raise ProductRecoveryRequiredError(
                "release report contains invalid fields"
            )

        if _sha256_file(archive_path) != digest:
            raise ProductRecoveryRequiredError(
                "stored release archive checksum mismatch"
            )
        try:
            with zipfile.ZipFile(archive_path, mode="r") as check:
                if check.testzip() is not None:
                    raise ProductRecoveryRequiredError(
                        "stored release ZIP failed integrity check"
                    )
        except zipfile.BadZipFile as exc:
            raise ProductRecoveryRequiredError(
                "stored release ZIP is invalid"
            ) from exc

        return self._result(spec, final_dir, report, reused=True)

    @staticmethod
    def _result(
        spec: ProductSpec,
        final_dir: Path,
        report: Mapping[str, Any],
        *,
        reused: bool,
    ) -> ProductBuildResult:
        return ProductBuildResult(
            request_id=spec.request_id,
            product_type=spec.product_type,
            project_name=spec.project_name,
            project_directory=str(final_dir / spec.project_name),
            archive_path=str(final_dir / "release.zip"),
            archive_sha256=str(report["archive_sha256"]),
            file_count=int(report["file_count"]),
            validation=dict(report["validation"]),
            capabilities=tuple(report.get("capabilities", ())),
            reused_existing=reused,
        )
