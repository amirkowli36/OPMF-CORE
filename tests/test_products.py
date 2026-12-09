from __future__ import annotations
import hashlib
import json
import zipfile
from pathlib import Path
import pytest
from opmf.products import ProductBuildFactory, ProductRecoveryRequiredError, ProductRequestConflictError, ProductSpec

class Validator:
    def __init__(self): self.calls = 0
    def validate(self, workspace: Path):
        self.calls += 1
        assert (workspace / "bot.py").is_file()
        assert (workspace / "tests" / "test_bot.py").is_file()
        return {"status":"passed","engine":"fake"}

def spec(**changes):
    values = {"request_id":"7e47e8f4-c486-42c6-9eb3-3cd1e7a65a91","product_type":"telegram.ai_support","project_name":"store_support_bot","display_name":"Store Support","description":"Customer support"}
    values.update(changes)
    return ProductSpec(**values)

def test_product_zip_hash_and_repeat(tmp_path):
    validator = Validator()
    factory = ProductBuildFactory(tmp_path, validator=validator)
    first, second = factory.build(spec()), factory.build(spec())
    assert first.reused_existing is False and second.reused_existing is True
    assert validator.calls == 1
    assert hashlib.sha256(Path(first.archive_path).read_bytes()).hexdigest() == first.archive_sha256
    with zipfile.ZipFile(first.archive_path) as z:
        assert z.testzip() is None
        assert "store_support_bot/bot.py" in z.namelist()
    manifest = json.loads((Path(first.project_directory) / "opmf-product.json").read_text())
    assert manifest["request_sha256"] == spec().fingerprint

def test_secret_fields_and_traversal_rejected():
    with pytest.raises(ValueError): ProductSpec.from_mapping({**spec().to_dict(), "LLM_API_KEY":"secret"})
    with pytest.raises(ValueError): spec(project_name="../outside")

def test_request_conflict(tmp_path):
    factory = ProductBuildFactory(tmp_path, validator=Validator())
    factory.build(spec())
    with pytest.raises(ProductRequestConflictError): factory.build(spec(display_name="Other"))

def test_malformed_report_fails_closed(tmp_path):
    factory = ProductBuildFactory(tmp_path, validator=Validator())
    result = factory.build(spec())
    (Path(result.archive_path).parent / "release-report.json").write_text("[]")
    with pytest.raises(ProductRecoveryRequiredError): factory.build(spec())
