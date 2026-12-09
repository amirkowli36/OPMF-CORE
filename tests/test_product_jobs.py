from __future__ import annotations
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
import pytest
from opmf.integrations.product_jobs import create_customer_product_handler
from opmf.memory.jobs import Job
from opmf.products import ProductBuildFactory

class Validator:
    def validate(self, workspace: Path): return {"status":"passed"}

def test_customer_generate_job(tmp_path):
    request_id = "7e47e8f4-c486-42c6-9eb3-3cd1e7a65a91"
    now = datetime.now(UTC)
    job = Job(job_id=str(uuid4()), job_type="customer.generate", idempotency_key=f"customer:{request_id}", payload={"request_id":request_id,"product_type":"telegram.ai_support","project_name":"store_support_bot","display_name":"Store Support","description":"test"}, status="running", attempts=1, max_attempts=3, created_at=now, updated_at=now, available_at=now, claimed_by="worker-01", lease_expires_at=now+timedelta(minutes=5))
    handler = create_customer_product_handler(ProductBuildFactory(tmp_path, validator=Validator()))
    one = handler(job); two = handler(job)
    assert one["archive_sha256"] == two["archive_sha256"]
    assert one["reused_existing"] is False and two["reused_existing"] is True
    job.payload["LLM_API_KEY"] = "not-allowed"
    with pytest.raises(ValueError): handler(job)
