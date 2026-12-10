from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from opmf.integrations.product_jobs import (
    create_autonomous_customer_request_handler,
)
from opmf.memory.jobs import Job
from opmf.products import (
    ProductBuildFactory,
    ProductIntentError,
    ProductRequestCoordinator,
    ProductRequestRoutingError,
)
from opmf.resources import (
    ResourceCandidate,
    ResourceDiscoveryService,
    ResourceKind,
    make_candidate_id,
)


class PassingValidator:
    def validate(self, workspace: Path) -> dict[str, object]:
        assert (workspace / "bot.py").is_file()
        assert (workspace / "tests" / "test_bot.py").is_file()
        return {"status": "passed", "engine": "test-double", "tests": 7}


class RecordingResourceProvider:
    provider_id = "fixture.resources"
    supported_kinds = (ResourceKind.REPOSITORY,)

    def __init__(self) -> None:
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        source = "https://github.com/example/restaurant-starter"
        return (
            ResourceCandidate(
                candidate_id=make_candidate_id(
                    self.provider_id,
                    ResourceKind.REPOSITORY,
                    source,
                    None,
                ),
                kind=ResourceKind.REPOSITORY,
                title="example/restaurant-starter",
                description="Restaurant starter repository.",
                source_url=source,
                provider_id=self.provider_id,
                publisher="example",
                license_id="MIT",
                trust_flags=("revision_unpinned",),
            ),
        )


def make_coordinator(tmp_path: Path):
    provider = RecordingResourceProvider()
    factory = ProductBuildFactory(
        tmp_path / "releases",
        validator=PassingValidator(),
    )
    service = ResourceDiscoveryService((provider,))
    return ProductRequestCoordinator(factory, service), provider, factory


def test_router_builds_a_registered_instagram_product_automatically(
    tmp_path: Path,
) -> None:
    coordinator, provider, _ = make_coordinator(tmp_path)
    request_id = str(uuid4())

    outcome = coordinator.handle(
        "یک ربات اینستاگرامی برای مدیریت دایرکت‌ها بساز",
        request_id=request_id,
    )

    assert outcome.route == "registered_product"
    assert outcome.request_id == request_id
    assert outcome.product_result is not None
    assert outcome.discovery_report is None
    assert outcome.product_result.product_type == "instagram.dm_support"
    assert "instagram.inbound_dm_webhook" in outcome.product_result.capabilities
    assert provider.queries == []


@pytest.mark.parametrize(
    "request_text",
    [
        "Build a restaurant website with Telegram notifications.",
        "Create an Instagram-integrated website for a restaurant.",
        "Build an e-commerce web app with a Telegram bot.",
        "یک وب‌سایت برای رستوران با منوی دیجیتال و اتصال به تلگرام بساز",
    ],
)
def test_router_discovers_web_or_app_requests_with_channel_integrations(
    tmp_path: Path,
    request_text: str,
) -> None:
    coordinator, provider, _ = make_coordinator(tmp_path)

    outcome = coordinator.handle(request_text)

    assert outcome.route == "resource_discovery"
    assert outcome.discovery_report is not None
    assert provider.queries[0].query == request_text


def test_router_automatically_searches_all_resource_categories_for_unknown_product(
    tmp_path: Path,
) -> None:
    coordinator, provider, _ = make_coordinator(tmp_path)
    request_id = str(uuid4())
    request_text = "یک وب‌سایت برای رستوران با منو و سفارش آنلاین بساز"

    outcome = coordinator.handle(request_text, request_id=request_id)

    assert outcome.route == "resource_discovery"
    assert outcome.request_id == request_id
    assert outcome.product_result is None
    assert outcome.discovery_report is not None
    assert outcome.discovery_report.status == "completed"
    assert len(outcome.discovery_report.candidates) == 1
    assert provider.queries[0].query == request_text
    assert set(provider.queries[0].kinds) == set(
        ProductRequestCoordinator.DEFAULT_RESOURCE_KINDS
    )


def test_router_rejects_instagram_comment_to_dm_without_bot_keyword(
    tmp_path: Path,
) -> None:
    coordinator, provider, _ = make_coordinator(tmp_path)

    with pytest.raises(ProductIntentError, match="comment-triggered private replies"):
        coordinator.handle("Instagram comment-to-DM automation")

    assert provider.queries == []


def test_router_does_not_hide_known_but_unsupported_instagram_capabilities(
    tmp_path: Path,
) -> None:
    coordinator, provider, _ = make_coordinator(tmp_path)

    with pytest.raises(ProductIntentError, match="comment-triggered private replies"):
        coordinator.handle(
            "یک ربات اینستاگرامی با قابلیت کامنت به دایرکت بساز"
        )

    assert provider.queries == []


def test_router_does_not_fallback_for_ambiguous_multi_product_requests(
    tmp_path: Path,
) -> None:
    coordinator, provider, _ = make_coordinator(tmp_path)

    with pytest.raises(ProductIntentError, match="multiple product profiles"):
        coordinator.handle("یک ربات برای اینستاگرام و تلگرام بساز")

    assert provider.queries == []


def test_router_rejects_long_unknown_requests_instead_of_silently_truncating(
    tmp_path: Path,
) -> None:
    coordinator, provider, _ = make_coordinator(tmp_path)

    with pytest.raises(ProductRequestRoutingError, match="1-400 characters"):
        coordinator.handle("restaurant website " + ("details " * 60))

    assert provider.queries == []


def test_router_rejects_noncanonical_request_ids(tmp_path: Path) -> None:
    coordinator, _, _ = make_coordinator(tmp_path)

    with pytest.raises(ValueError, match="canonical UUID"):
        coordinator.handle("Build a restaurant website.", request_id="not-a-uuid")


def make_job(
    *,
    request_id: str,
    request_text: str,
    payload_updates: dict[str, object] | None = None,
    idempotency_key: str | None = None,
) -> Job:
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "request_id": request_id,
        "request_text": request_text,
    }
    payload.update(payload_updates or {})
    return Job(
        job_id=str(uuid4()),
        job_type="customer.autonomous_request",
        idempotency_key=(
            idempotency_key
            if idempotency_key is not None
            else f"customer-autonomous-request:{request_id}"
        ),
        payload=payload,
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
    )


def test_autonomous_customer_worker_routes_unknown_website_request(
    tmp_path: Path,
) -> None:
    _, provider, factory = make_coordinator(tmp_path)
    handler = create_autonomous_customer_request_handler(
        factory,
        ResourceDiscoveryService((provider,)),
    )
    request_id = str(uuid4())

    result = handler(
        make_job(
            request_id=request_id,
            request_text="Build a restaurant website with a digital menu.",
        )
    )

    assert result["route"] == "resource_discovery"
    assert result["request_id"] == request_id
    assert result["resource_report"]["candidate_count"] == 1


def test_autonomous_customer_worker_routes_known_telegram_request(
    tmp_path: Path,
) -> None:
    _, provider, factory = make_coordinator(tmp_path)
    handler = create_autonomous_customer_request_handler(
        factory,
        ResourceDiscoveryService((provider,)),
    )
    request_id = str(uuid4())

    result = handler(
        make_job(
            request_id=request_id,
            request_text="یک ربات تلگرامی بساز",
        )
    )

    assert result["route"] == "registered_product"
    assert result["product_result"]["product_type"] == "telegram.ai_support"
    assert provider.queries == []


def test_autonomous_customer_worker_rejects_secret_payload_fields(
    tmp_path: Path,
) -> None:
    _, provider, factory = make_coordinator(tmp_path)
    handler = create_autonomous_customer_request_handler(
        factory,
        ResourceDiscoveryService((provider,)),
    )

    with pytest.raises(ValueError, match="request_id and request_text"):
        handler(
            make_job(
                request_id=str(uuid4()),
                request_text="Build a restaurant website.",
                payload_updates={"GITHUB_TOKEN": "must-not-be-accepted"},
            )
        )


def test_autonomous_customer_worker_rejects_wrong_idempotency_key(
    tmp_path: Path,
) -> None:
    _, provider, factory = make_coordinator(tmp_path)
    handler = create_autonomous_customer_request_handler(
        factory,
        ResourceDiscoveryService((provider,)),
    )
    job = make_job(
        request_id=str(uuid4()),
        request_text="Build a restaurant website.",
        idempotency_key="customer-autonomous-request:wrong",
    )

    with pytest.raises(ValueError, match="invalid idempotency key"):
        handler(job)
