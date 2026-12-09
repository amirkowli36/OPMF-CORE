"""Deterministic, validated and idempotent customer product packaging."""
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
from opmf.products.models import ProductSpec

class ProductRecoveryRequiredError(RuntimeError): pass
class ProductRequestConflictError(RuntimeError): pass
class ProductValidationError(RuntimeError): pass

class ProductValidator(Protocol):
    def validate(self, workspace: Path) -> Mapping[str, Any]: ...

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
    reused_existing: bool = False
    def to_dict(self) -> dict[str, Any]:
        return {"request_id": self.request_id, "product_type": self.product_type, "project_name": self.project_name, "project_directory": self.project_directory, "archive_path": self.archive_path, "archive_sha256": self.archive_sha256, "file_count": self.file_count, "validation": dict(self.validation), "reused_existing": self.reused_existing}

def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""): h.update(chunk)
    return h.hexdigest()

def _template() -> dict[str, bytes]:
    root = resource_files("opmf.products.template_files.telegram_ai_support")
    result: dict[str, bytes] = {}
    def walk(directory: Any, prefix: PurePosixPath) -> None:
        for item in directory.iterdir():
            if item.name in {"__init__.py", "__pycache__"} or item.name.endswith((".pyc", ".pyo")): continue
            relative = prefix / item.name
            if relative.is_absolute() or ".." in relative.parts or "\\" in relative.as_posix(): raise ProductValidationError("unsafe template path")
            if item.is_dir(): walk(item, relative)
            elif item.is_file():
                data = item.read_bytes()
                if len(data) > 2_000_000: raise ProductValidationError("template file exceeds size limit")
                result[relative.as_posix()] = data
    walk(root, PurePosixPath())
    if not result: raise ProductValidationError("template is empty")
    return result

class ProductBuildFactory:
    def __init__(self, output_root: str | Path, *, validator: ProductValidator, generator_version: str = "0.1.0") -> None:
        if validator is None or not callable(getattr(validator, "validate", None)): raise ValueError("sandbox validator is required")
        root = Path(output_root).expanduser()
        if root.is_symlink(): raise ValueError("output_root cannot be a symbolic link")
        root.mkdir(parents=True, exist_ok=True)
        self.output_root = root.resolve(strict=True)
        if self.output_root == Path(self.output_root.anchor): raise ValueError("output_root cannot be filesystem root")
        self.validator = validator
        self.generator_version = generator_version

    def build(self, spec: ProductSpec) -> ProductBuildResult:
        if not isinstance(spec, ProductSpec): raise TypeError("spec must be ProductSpec")
        target = self.output_root / spec.request_id
        if target.is_symlink(): raise ProductRecoveryRequiredError("release directory cannot be a symlink")
        if target.exists(): return self._reuse(spec, target)
        stage = Path(tempfile.mkdtemp(prefix=f".opmf-{spec.request_id}-", dir=self.output_root))
        try:
            project = stage / spec.project_name
            project.mkdir()
            for name, data in sorted(_template().items()):
                rel = PurePosixPath(name)
                dest = project.joinpath(*rel.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
            validation = dict(self.validator.validate(project))
            if validation.get("status") != "passed": raise ProductValidationError("generated project tests did not pass")
            records = []
            for item in sorted(x for x in project.rglob("*") if x.is_file()):
                records.append({"path": item.relative_to(project).as_posix(), "size_bytes": item.stat().st_size, "sha256": _digest(item)})
            manifest = {"schema_version": 1, "request_id": spec.request_id, "product_type": spec.product_type, "project_name": spec.project_name, "display_name": spec.display_name, "description": spec.description, "request_sha256": spec.fingerprint, "generator_version": self.generator_version, "template_version": 1, "created_at": datetime.now(UTC).isoformat(), "files": records, "validation": validation}
            (project / "opmf-product.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
            archive = stage / "release.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as output:
                for item in sorted(x for x in project.rglob("*") if x.is_file()):
                    output.write(item, (PurePosixPath(spec.project_name) / item.relative_to(project).as_posix()).as_posix())
            with zipfile.ZipFile(archive) as check:
                if check.testzip() is not None: raise ProductValidationError("ZIP integrity check failed")
            report = {"schema_version": 1, "request_sha256": spec.fingerprint, "archive_sha256": _digest(archive), "file_count": len(records) + 1, "validation": validation, "project_name": spec.project_name, "product_type": spec.product_type, "generator_version": self.generator_version}
            (stage / "release-report.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(stage, target)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        return self._result(spec, target, report, False)

    def _reuse(self, spec: ProductSpec, target: Path) -> ProductBuildResult:
        report_path, archive = target / "release-report.json", target / "release.zip"
        if report_path.is_symlink() or archive.is_symlink() or not report_path.is_file() or not archive.is_file(): raise ProductRecoveryRequiredError("incomplete or symlinked release requires inspection")
        try: report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc: raise ProductRecoveryRequiredError("release report is unreadable") from exc
        if not isinstance(report, dict) or report.get("schema_version") != 1: raise ProductRecoveryRequiredError("release report has invalid structure")
        if report.get("request_sha256") != spec.fingerprint: raise ProductRequestConflictError("request ID belongs to different metadata")
        digest = report.get("archive_sha256")
        if not isinstance(digest, str) or len(digest) != 64 or isinstance(report.get("file_count"), bool) or not isinstance(report.get("file_count"), int) or report["file_count"] < 1 or not isinstance(report.get("validation"), dict) or report["validation"].get("status") != "passed": raise ProductRecoveryRequiredError("release report contains invalid fields")
        if _digest(archive) != digest: raise ProductRecoveryRequiredError("release checksum mismatch")
        try:
            with zipfile.ZipFile(archive) as check:
                if check.testzip() is not None: raise ProductRecoveryRequiredError("stored ZIP failed integrity check")
        except zipfile.BadZipFile as exc: raise ProductRecoveryRequiredError("stored ZIP is invalid") from exc
        return self._result(spec, target, report, True)

    @staticmethod
    def _result(spec: ProductSpec, target: Path, report: Mapping[str, Any], reused: bool) -> ProductBuildResult:
        return ProductBuildResult(spec.request_id, spec.product_type, spec.project_name, str(target / spec.project_name), str(target / "release.zip"), str(report["archive_sha256"]), int(report["file_count"]), dict(report["validation"]), reused)
