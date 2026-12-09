from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from opmf.integrations.resource_jobs import create_resource_discovery_handler
from opmf.memory.jobs import Job
from opmf.resources import (
    BraveImageSearchProvider,
    BraveWebSearchProvider,
    GitHubRepositoryProvider,
    HuggingFaceModelProvider,
    NpmPackageProvider,
    ResourceCandidate,
    ResourceDiscoveryService,
    ResourceIntegrationGate,
    ResourceIntegrationRejected,
    ResourceKind,
    ResourceQuery,
    ResourceQueryError,
    ResourceValidationEvidence,
    create_default_resource_providers,
)


class FakeJsonHttpClient:
    def __init__(self, *responses: object) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, str], int]] = []

    def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        timeout_seconds: int,
    ) -> object:
        self.calls.append((url, dict(headers), timeout_seconds))
        if not self.responses:
            raise AssertionError("unexpected provider HTTP request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_resource_query_is_bounded_and_rejects_untrusted_kinds() -> None:
    query = ResourceQuery(
        query="restaurant website",
        kinds=(ResourceKind.REPOSITORY, ResourceKind.DESIGN_ASSET),
        limit_per_provider=5,
    )
    assert query.to_dict()["kinds"] == ["repository", "design_asset"]

    with pytest.raises(ResourceQueryError, match="between 1 and 20"):
        ResourceQuery(
            query="site",
            kinds=(ResourceKind.REPOSITORY,),
            limit_per_provider=True,
        )
    with pytest.raises(ResourceQueryError, match="unique"):
        ResourceQuery(
            query="site",
            kinds=(ResourceKind.REPOSITORY, ResourceKind.REPOSITORY),
        )
    with pytest.raises(ResourceQueryError, match="ResourceKind"):
        ResourceQuery(query="site", kinds=("repository",))  # type: ignore[arg-type]


def test_github_provider_returns_provenance_and_flags_unpinned_branch() -> None:
    client = FakeJsonHttpClient(
        {
            "items": [
                {
                    "full_name": "example/restaurant-site",
                    "html_url": "https://github.com/example/restaurant-site",
                    "description": "Restaurant website starter.",
                    "owner": {"login": "example"},
                    "license": {"spdx_id": "MIT"},
                    "pushed_at": "2026-12-01T00:00:00Z",
                    "default_branch": "main",
                    "stargazers_count": 125,
                    "forks_count": 20,
                    "topics": ["restaurant", "website"],
                    "archived": False,
                }
            ]
        }
    )
    provider = GitHubRepositoryProvider(
        token="host-owned-test-token",
        http_client=client,
    )
    query = ResourceQuery(
        query="restaurant website",
        kinds=(ResourceKind.REPOSITORY,),
    )

    results = provider.search(query)

    assert len(results) == 1
    assert results[0].title == "example/restaurant-site"
    assert results[0].license_id == "MIT"
    assert results[0].revision is None
    assert "revision_unpinned" in results[0].trust_flags
    assert results[0].metadata["topics"] == ("restaurant", "website")
    assert client.calls[0][1]["Authorization"] == "Bearer host-owned-test-token"
    with pytest.raises(TypeError):
        results[0].metadata["stars"] = 1  # type: ignore[index]


def test_github_provider_drops_unsafe_repository_urls() -> None:
    client = FakeJsonHttpClient(
        {
            "items": [
                {
                    "full_name": "bad/repo",
                    "html_url": "http://github.com/bad/repo",
                    "owner": {"login": "bad"},
                }
            ]
        }
    )
    provider = GitHubRepositoryProvider(http_client=client)

    assert provider.search(
        ResourceQuery(query="bad repo", kinds=(ResourceKind.REPOSITORY,))
    ) == ()


def test_npm_provider_pins_exact_package_version_without_installing() -> None:
    client = FakeJsonHttpClient(
        {
            "objects": [
                {
                    "package": {
                        "name": "@example/ui-kit",
                        "version": "2.4.1",
                        "description": "Restaurant UI components.",
                        "license": "MIT",
                        "publisher": {"username": "example"},
                        "date": "2026-11-01T10:00:00Z",
                        "keywords": ["react", "restaurant"],
                    }
                }
            ]
        }
    )
    result = NpmPackageProvider(http_client=client).search(
        ResourceQuery(query="restaurant UI", kinds=(ResourceKind.PACKAGE,))
    )

    assert result[0].revision == "2.4.1"
    assert result[0].source_url == "https://www.npmjs.com/package/@example%2Fui-kit"
    assert result[0].license_id == "MIT"
    assert len(client.calls) == 1


def test_huggingface_provider_retains_immutable_model_revision() -> None:
    sha = "a" * 40
    client = FakeJsonHttpClient(
        [
            {
                "id": "example/restaurant-classifier",
                "sha": sha,
                "pipeline_tag": "text-classification",
                "lastModified": "2026-12-01T00:00:00Z",
                "tags": ["license:apache-2.0", "pytorch"],
                "downloads": 12_000,
                "likes": 88,
                "gated": False,
            }
        ]
    )
    result = HuggingFaceModelProvider(http_client=client).search(
        ResourceQuery(query="restaurant", kinds=(ResourceKind.MODEL,))
    )

    assert result[0].revision == sha
    assert result[0].license_id == "Apache-2.0"
    assert "model_card_not_reviewed" in result[0].trust_flags


def test_brave_web_provider_separates_docs_and_api_tool_queries() -> None:
    client = FakeJsonHttpClient(
        {
            "web": {
                "results": [
                    {
                        "title": "Official framework guide",
                        "url": "https://docs.example.dev/start",
                        "description": "Framework documentation.",
                        "page_age": "3 days ago",
                        "language": "en",
                        "subtype": "generic",
                    }
                ]
            }
        },
        {
            "web": {
                "results": [
                    {
                        "title": "Official API SDK",
                        "url": "https://api.example.dev/sdk",
                        "description": "API integration.",
                        "page_age": "1 week ago",
                        "language": "en",
                        "subtype": "generic",
                    }
                ]
            }
        },
    )
    provider = BraveWebSearchProvider("host-secret", http_client=client)
    results = provider.search(
        ResourceQuery(
            query="restaurant ordering",
            kinds=(ResourceKind.DOCUMENTATION, ResourceKind.API_TOOL),
        )
    )

    assert [item.kind for item in results] == [
        ResourceKind.DOCUMENTATION,
        ResourceKind.API_TOOL,
    ]
    assert "license_unknown" in results[0].trust_flags
    assert len(client.calls) == 2
    assert all(
        call[1]["X-Subscription-Token"] == "host-secret" for call in client.calls
    )
    assert all("host-secret" not in call[0] for call in client.calls)


def test_brave_image_provider_returns_asset_source_without_downloading() -> None:
    client = FakeJsonHttpClient(
        {
            "results": [
                {
                    "title": "Restaurant hero image",
                    "url": "https://images.example.dev/page",
                    "source": "images.example.dev",
                    "properties": {
                        "url": "https://cdn.example.dev/hero.png",
                        "width": 1600,
                        "height": 900,
                    },
                    "thumbnail": {
                        "src": "https://proxy.example.dev/thumb.jpg",
                        "width": 500,
                        "height": 281,
                    },
                    "confidence": "high",
                    "page_fetched": "2026-12-01T00:00:00Z",
                }
            ]
        }
    )
    results = BraveImageSearchProvider("host-secret", http_client=client).search(
        ResourceQuery(
            query="minimal restaurant website hero",
            kinds=(ResourceKind.DESIGN_ASSET,),
        )
    )

    assert results[0].metadata["asset_url"] == "https://cdn.example.dev/hero.png"
    assert results[0].metadata["width"] == 1600
    assert "usage_rights_not_verified" in results[0].trust_flags
    assert "asset_not_downloaded" in results[0].trust_flags


def test_service_keeps_partial_results_and_sanitizes_provider_failures() -> None:
    good = GitHubRepositoryProvider(
        http_client=FakeJsonHttpClient(
            {
                "items": [
                    {
                        "full_name": "demo/site",
                        "html_url": "https://github.com/demo/site",
                        "owner": {"login": "demo"},
                    }
                ]
            }
        )
    )

    class FailingProvider:
        provider_id = "failing.provider"
        supported_kinds = (ResourceKind.REPOSITORY,)

        def search(self, query: ResourceQuery) -> tuple[ResourceCandidate, ...]:
            raise RuntimeError("private-token-should-not-leak")

    report = ResourceDiscoveryService((good, FailingProvider())).search(
        ResourceQuery(
            query="restaurant site",
            kinds=(ResourceKind.REPOSITORY,),
        )
    )

    assert report.status == "partial"
    assert len(report.candidates) == 1
    assert report.failures[0].error_type == "RuntimeError"
    assert "private-token" not in str(report.to_dict())


def test_service_limits_total_candidates() -> None:
    client = FakeJsonHttpClient(
        {
            "items": [
                {
                    "full_name": f"demo/site-{index}",
                    "html_url": f"https://github.com/demo/site-{index}",
                    "owner": {"login": "demo"},
                }
                for index in range(5)
            ]
        }
    )
    report = ResourceDiscoveryService(
        (GitHubRepositoryProvider(http_client=client),),
        max_candidates=2,
    ).search(
        ResourceQuery(query="restaurant", kinds=(ResourceKind.REPOSITORY,))
    )
    assert len(report.candidates) == 2


def _candidate_for_gate() -> ResourceCandidate:
    return GitHubRepositoryProvider(
        http_client=FakeJsonHttpClient(
            {
                "items": [
                    {
                        "full_name": "example/approved-lib",
                        "html_url": "https://github.com/example/approved-lib",
                        "owner": {"login": "example"},
                        "license": {"spdx_id": "MIT"},
                    }
                ]
            }
        )
    ).search(
        ResourceQuery(query="approved lib", kinds=(ResourceKind.REPOSITORY,))
    )[0]


def _evidence(candidate_id: str, **updates: object) -> ResourceValidationEvidence:
    values: dict[str, object] = {
        "candidate_id": candidate_id,
        "pinned_revision": "a" * 40,
        "content_sha256": "b" * 64,
        "license_id": "MIT",
        "sbom_sha256": "c" * 64,
        "security_scan_passed": True,
        "sandbox_tests_passed": True,
        "sandbox_network_disabled": True,
        "provenance_verified": True,
        "evidence_id": "validation-run-001",
    }
    values.update(updates)
    return ResourceValidationEvidence(**values)  # type: ignore[arg-type]


def test_integration_gate_requires_complete_security_and_provenance_evidence() -> None:
    candidate = _candidate_for_gate()
    gate = ResourceIntegrationGate()

    with pytest.raises(ResourceIntegrationRejected, match="sandbox_tests_not_passed"):
        gate.propose(
            candidate,
            _evidence(candidate.candidate_id, sandbox_tests_passed=False),
            target_capability="web.frontend_components",
        )

    proposal = gate.propose(
        candidate,
        _evidence(candidate.candidate_id),
        target_capability="web.frontend_components",
    )
    assert proposal.candidate_id == candidate.candidate_id
    assert proposal.to_dict()["status"] == "proposed"


def test_integration_gate_supports_exact_semver_for_registry_packages() -> None:
    client = FakeJsonHttpClient(
        {
            "objects": [
                {
                    "package": {
                        "name": "safe-ui",
                        "version": "1.2.3",
                        "license": "MIT",
                    }
                }
            ]
        }
    )
    candidate = NpmPackageProvider(http_client=client).search(
        ResourceQuery(query="safe ui", kinds=(ResourceKind.PACKAGE,))
    )[0]
    evidence = _evidence(candidate.candidate_id, pinned_revision="1.2.3")
    proposal = ResourceIntegrationGate().propose(
        candidate,
        evidence,
        target_capability="web.ui_components",
    )
    assert proposal.pinned_revision == "1.2.3"


def test_default_providers_are_modular_and_brave_is_opt_in() -> None:
    base = create_default_resource_providers()
    assert {provider.provider_id for provider in base} == {
        "github.repositories",
        "npm.packages",
        "huggingface.models",
    }
    configured = create_default_resource_providers(brave_api_key="test-key")
    assert {provider.provider_id for provider in configured} == {
        "github.repositories",
        "npm.packages",
        "huggingface.models",
        "brave.web",
        "brave.images",
    }


def test_resource_discovery_worker_rejects_secret_payload_fields() -> None:
    request_id = str(uuid4())
    now = datetime.now(UTC)
    job = Job(
        job_id=str(uuid4()),
        job_type="resource.discover",
        idempotency_key=f"resources:{request_id}",
        payload={
            "request_id": request_id,
            "query": "restaurant website",
            "kinds": ["repository"],
            "GITHUB_TOKEN": "must-not-be-accepted",
        },
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
    )
    service = ResourceDiscoveryService(
        (GitHubRepositoryProvider(http_client=FakeJsonHttpClient({"items": []})),)
    )

    with pytest.raises(ValueError, match="request_id, query, and kinds"):
        create_resource_discovery_handler(service)(job)


def test_resource_discovery_worker_dispatches_host_configured_providers() -> None:
    request_id = str(uuid4())
    now = datetime.now(UTC)
    job = Job(
        job_id=str(uuid4()),
        job_type="resource.discover",
        idempotency_key=f"resources:{request_id}",
        payload={
            "request_id": request_id,
            "query": "restaurant website",
            "kinds": ["repository"],
        },
        status="running",
        attempts=1,
        max_attempts=3,
        created_at=now,
        updated_at=now,
        available_at=now,
    )
    service = ResourceDiscoveryService(
        (GitHubRepositoryProvider(http_client=FakeJsonHttpClient({"items": []})),)
    )

    result = create_resource_discovery_handler(service)(job)

    assert result["status"] == "completed"
    assert result["candidate_count"] == 0


def test_resource_candidate_rejects_non_https_source() -> None:
    from opmf.resources.models import make_candidate_id

    source = "http://github.com/example/repo"
    kind = ResourceKind.REPOSITORY
    provider = "github.repositories"
    with pytest.raises(ValueError, match="HTTPS"):
        ResourceCandidate(
            candidate_id=make_candidate_id(provider, kind, source, None),
            kind=kind,
            title="example/repo",
            description="",
            source_url=source,
            provider_id=provider,
            publisher="example",
        )
