from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from opmf.integrations.product_jobs import (
    create_customer_product_request_handler,
)
from opmf.memory.jobs import Job
from opmf.products import (
    CapabilityComposer,
    CapabilityCompositionError,
    ProductBuildFactory,
    ProductIntentError,
    ProductIntentPlanner,
    ProductRequestConflictError,
)


class PassingValidator:
    def validate(self, workspace: Path) -> dict[str, object]:
        assert (workspace / "bot.py").is_file()
        assert (workspace / "tests" / "test_bot.py").is_file()
        return {"status": "passed", "engine": "test-double", "tests": 7}


def test_planner_resolves_persian_instagram_request_to_full_bundle() -> None:
    plan = ProductIntentPlanner().plan(
        "یک ربات اینستاگرامی برای مدیریت دایرکت‌ها و پاسخ‌گویی بساز",
        request_id=str(uuid4()),
    )

    assert plan.spec.product_type == "instagram.dm_support"
    assert plan.spec.project_name == "instagram_automation_bot"
    assert "instagram.inbound_dm_webhook" in plan.capability_plan.capability_ids
    assert "instagram.webhook_signature_validation" in (
        plan.capability_plan.capability_ids
    )
    assert "assistant.openai_compatible_responses" in (
        plan.capability_plan.capability_ids
    )
    assert "instagram.response_window_guard" in plan.capability_plan.capability_ids


def test_planner_resolves_telegram_request() -> None:
    plan = ProductIntentPlanner().plan(
        "Build a Telegram bot for AI support.",
        request_id=str(uuid4()),
    )

    assert plan.spec.product_type == "telegram.ai_support"
    assert "telegram.long_polling" in plan.capability_plan.capability_ids


@pytest.mark.parametrize(
    "request_text",
    [
        "Build a restaurant website.",
        "Make me a Discord bot.",
        "Create an automation system.",
    ],
)
def test_planner_does_not_guess_unregistered_products(request_text: str) -> None:
    with pytest.raises(ProductIntentError, match="no registered product"):
        ProductIntentPlanner().plan(request_text)


def test_planner_rejects_requests_matching_multiple_product_profiles() -> None:
    with pytest.raises(ProductIntentError, match="multiple product profiles"):
        ProductIntentPlanner().plan("یک ربات برای اینستاگرام و تلگرام بساز")


def test_planner_rejects_unsupported_instagram_comment_to_dm() -> None:
    with pytest.raises(ProductIntentError, match="comment-triggered private replies"):
        ProductIntentPlanner().plan(
            "یک ربات اینستاگرامی با قابلیت کامنت به دایرکت بساز"
        )


def test_composer_rejects_capabilities_not_in_profile() -> None:
    with pytest.raises(CapabilityCompositionError, match="not available"):
        CapabilityComposer().compose(
            "instagram.dm_support",
            requested=("instagram.comment_to_dm",),
        )


def test_build_from_request_embeds_the_composed_blueprint(
    tmp_path: Path,
) -> None:
    request_id = str(uuid4())
    factory = ProductBuildFactory(
        tmp_path / "releases",
        validator=PassingValidator(),
    )

    first = factory.build_from_request(
        "یک ربات اینستاگرامی برای مدیریت دایرکت‌ها بساز",
        request_id=request_id,
    )
    second = factory.build_from_request(
        "یک ربات اینستاگرامی برای مدیریت دایرکت‌ها بساز",
        request_id=request_id,
    )

    assert first.product_type == "instagram.dm_support"
    assert first.reused_existing is False
    assert second.reused_existing is True
    assert "instagram.inbound_dm_webhook" in first.capabilities

    project_dir = Path(first.project_directory)
    capability_manifest = json.loads(
        (project_dir / "opmf-capabilities.json").read_text(encoding="utf-8")
    )
    product_manifest = json.loads(
        (project_dir / "opmf-product.json").read_text(encoding="utf-8")
    )
    assert capability_manifest["profile_id"] == "instagram.dm_support.v1"
    assert product_manifest["capabilities"] == list(first.capabilities)
    included_ids = [item["id"] for item in capability_manifest["capabilities"]]
    assert "instagram.webhook_signature_validation" in included_ids
    assert "storage.sqlite_conversation_history" in included_ids


def test_build_from_request_rejects_same_id_for_different_intent(
    tmp_path: Path,
) -> None:
    request_id = str(uuid4())
    factory = ProductBuildFactory(
        tmp_path / "releases",
        validator=PassingValidator(),
    )
    factory.build_from_request(
        "یک ربات اینستاگرامی بساز",
        request_id=request_id,
    )

    with pytest.raises(ProductRequestConflictError, match="different"):
        factory.build_from_request(
            "یک ربات تلگرامی بساز",
            request_id=request_id,
        )


def test_customer_request_job_uses_the_natural_language_planner(
    tmp_path: Path,
) -> None:
    request_id = str(uuid4())
    now = datetime.now(UTC)
    job = Job(
        job_id=str(uuid4()),
        job_type="customer.request",
        idempotency_key=f"customer-request:{request_id}",
        payload={
            "request_id": request_id,
            "request_text": "یک ربات اینستاگرامی بساز",
        },
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
    )
    factory = ProductBuildFactory(
        tmp_path / "releases",
        validator=PassingValidator(),
    )

    result = create_customer_product_request_handler(factory)(job)

    assert result["product_type"] == "instagram.dm_support"
    assert "instagram.inbound_dm_webhook" in result["capabilities"]


def test_customer_request_job_rejects_unapproved_payload_fields(
    tmp_path: Path,
) -> None:
    request_id = str(uuid4())
    now = datetime.now(UTC)
    job = Job(
        job_id=str(uuid4()),
        job_type="customer.request",
        idempotency_key=f"customer-request:{request_id}",
        payload={
            "request_id": request_id,
            "request_text": "یک ربات اینستاگرامی بساز",
            "LLM_API_KEY": "must-not-be-accepted",
        },
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
    )
    factory = ProductBuildFactory(
        tmp_path / "releases",
        validator=PassingValidator(),
    )

    with pytest.raises(ValueError, match="request_id and request_text"):
        create_customer_product_request_handler(factory)(job)
