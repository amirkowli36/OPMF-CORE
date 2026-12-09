"""Host-configured resource discovery adapters.

Network responses are untrusted data. Providers return metadata only; they never
download, install, execute, or register discovered content.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any, Protocol
from urllib.parse import urlsplit

from opmf.resources.models import (
    ResourceCandidate,
    ResourceKind,
    ResourceQuery,
    make_candidate_id,
)


class ResourceProviderError(RuntimeError):
    """A resource catalog could not be queried or returned invalid data."""


class JsonHttpClient(Protocol):
    def get_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout_seconds: int,
    ) -> Any:
        """Fetch bounded JSON from a host-owned provider endpoint."""
        ...


class UrllibJsonClient:
    """Small standard-library JSON client with a strict response-size limit."""

    def __init__(self, *, max_response_bytes: int = 5_000_000) -> None:
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or not 1_024 <= max_response_bytes <= 20_000_000
        ):
            raise ValueError("max_response_bytes must be between 1 KiB and 20 MiB")
        self.max_response_bytes = max_response_bytes

    def get_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout_seconds: int,
    ) -> Any:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ResourceProviderError("provider endpoint must use HTTPS")
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with urllib.request.urlopen(
                request, timeout=timeout_seconds
            ) as response:
                body = response.read(self.max_response_bytes + 1)
        except (
            urllib.error.HTTPError,
            urllib.error.URLError,
            TimeoutError,
            OSError,
        ) as exc:
            raise ResourceProviderError(
                f"provider request failed: {type(exc).__name__}"
            ) from None
        if len(body) > self.max_response_bytes:
            raise ResourceProviderError("provider response exceeded its size limit")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ResourceProviderError("provider returned invalid JSON") from None


class ResourceSearchProvider(Protocol):
    provider_id: str
    supported_kinds: tuple[ResourceKind, ...]

    def search(self, query: ResourceQuery) -> tuple[ResourceCandidate, ...]:
        """Return untrusted metadata candidates for requested kinds."""
        ...


def _candidate(
    *,
    provider_id: str,
    kind: ResourceKind,
    title: str,
    description: str,
    source_url: str,
    publisher: str,
    license_id: str | None = None,
    revision: str | None = None,
    updated_at: str | None = None,
    trust_flags: tuple[str, ...] = (),
    metadata: Mapping[str, object] | None = None,
) -> ResourceCandidate:
    return ResourceCandidate(
        candidate_id=make_candidate_id(provider_id, kind, source_url, revision),
        kind=kind,
        title=title[:200],
        description=description[:2_000],
        source_url=source_url,
        provider_id=provider_id,
        publisher=publisher[:200],
        license_id=license_id,
        revision=revision,
        updated_at=updated_at,
        trust_flags=trust_flags,
        metadata=dict(metadata or {}),
    )


def _text(value: Any, limit: int = 2_000) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.replace("\x00", "").split())[:limit]


def _https_url(
    value: Any,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
) -> str | None:
    if not isinstance(value, str) or len(value) > 2_048:
        return None
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    if (
        allowed_hosts is not None
        and parsed.hostname.lower() not in allowed_hosts
    ):
        return None
    return value


class GitHubRepositoryProvider:
    """Search public GitHub repositories using the official REST search API."""

    provider_id = "github.repositories"
    supported_kinds = (ResourceKind.REPOSITORY,)
    endpoint = "https://api.github.com/search/repositories"

    def __init__(
        self,
        *,
        token: str | None = None,
        http_client: JsonHttpClient | None = None,
        timeout_seconds: int = 15,
    ) -> None:
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be between 1 and 60")
        if token is not None and (not isinstance(token, str) or not token.strip()):
            raise ValueError("token must be non-empty when provided")
        self.token = token
        self.http_client = http_client or UrllibJsonClient()
        self.timeout_seconds = timeout_seconds

    def search(self, query: ResourceQuery) -> tuple[ResourceCandidate, ...]:
        if ResourceKind.REPOSITORY not in query.kinds:
            return ()
        parameters = urllib.parse.urlencode(
            {
                "q": query.query,
                "sort": "stars",
                "order": "desc",
                "per_page": query.limit_per_provider,
            }
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "OPMF-Resource-Discovery/0.1",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        payload = self.http_client.get_json(
            f"{self.endpoint}?{parameters}",
            headers=headers,
            timeout_seconds=self.timeout_seconds,
        )
        if not isinstance(payload, Mapping) or not isinstance(
            payload.get("items"), list
        ):
            raise ResourceProviderError("GitHub returned an unsupported response")

        candidates: list[ResourceCandidate] = []
        for item in payload["items"]:
            if not isinstance(item, Mapping):
                continue
            full_name = _text(item.get("full_name"), 200)
            url = _https_url(item.get("html_url"), allowed_hosts=("github.com",))
            if not full_name or not url:
                continue
            license_data = item.get("license")
            license_id = (
                _text(license_data.get("spdx_id"), 100)
                if isinstance(license_data, Mapping)
                else ""
            ) or None
            flags = []
            if not license_id or license_id == "NOASSERTION":
                flags.append("license_unknown")
            if item.get("archived") is True:
                flags.append("repository_archived")
            flags.append("revision_unpinned")
            topics = item.get("topics")
            if not isinstance(topics, list):
                topics = []
            owner = item.get("owner")
            publisher = (
                _text(owner.get("login"), 200)
                if isinstance(owner, Mapping)
                else full_name.split("/", 1)[0]
            )
            candidates.append(
                _candidate(
                    provider_id=self.provider_id,
                    kind=ResourceKind.REPOSITORY,
                    title=full_name,
                    description=_text(item.get("description")),
                    source_url=url,
                    publisher=publisher or full_name.split("/", 1)[0],
                    license_id=license_id,
                    updated_at=_text(item.get("pushed_at"), 100) or None,
                    trust_flags=tuple(flags),
                    metadata={
                        "stars": item.get("stargazers_count", 0),
                        "forks": item.get("forks_count", 0),
                        "language": _text(item.get("language"), 100),
                        "default_branch": _text(item.get("default_branch"), 200),
                        "topics": [_text(value, 100) for value in topics[:30]],
                        "archived": item.get("archived") is True,
                    },
                )
            )
        return tuple(candidates)


class NpmPackageProvider:
    """Search the public npm registry without credentials or installation."""

    provider_id = "npm.packages"
    supported_kinds = (ResourceKind.PACKAGE,)
    endpoint = "https://registry.npmjs.org/-/v1/search"

    def __init__(
        self,
        *,
        http_client: JsonHttpClient | None = None,
        timeout_seconds: int = 15,
    ) -> None:
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be between 1 and 60")
        self.http_client = http_client or UrllibJsonClient()
        self.timeout_seconds = timeout_seconds

    def search(self, query: ResourceQuery) -> tuple[ResourceCandidate, ...]:
        if ResourceKind.PACKAGE not in query.kinds:
            return ()
        parameters = urllib.parse.urlencode(
            {"text": query.query, "size": query.limit_per_provider}
        )
        payload = self.http_client.get_json(
            f"{self.endpoint}?{parameters}",
            headers={"Accept": "application/json", "User-Agent": "OPMF/0.1"},
            timeout_seconds=self.timeout_seconds,
        )
        if not isinstance(payload, Mapping) or not isinstance(
            payload.get("objects"), list
        ):
            raise ResourceProviderError("npm returned an unsupported response")

        candidates: list[ResourceCandidate] = []
        for record in payload["objects"]:
            if not isinstance(record, Mapping):
                continue
            package = record.get("package")
            if not isinstance(package, Mapping):
                continue
            name = _text(package.get("name"), 214)
            version = _text(package.get("version"), 100)
            if not name or not version:
                continue
            safe_name = urllib.parse.quote(name, safe="@")
            url = f"https://www.npmjs.com/package/{safe_name}"
            license_id = _text(package.get("license"), 100) or None
            flags = () if license_id else ("license_unknown",)
            publisher_data = package.get("publisher")
            publisher = (
                _text(publisher_data.get("username"), 200)
                if isinstance(publisher_data, Mapping)
                else ""
            )
            keywords = package.get("keywords")
            if not isinstance(keywords, list):
                keywords = []
            candidates.append(
                _candidate(
                    provider_id=self.provider_id,
                    kind=ResourceKind.PACKAGE,
                    title=name,
                    description=_text(package.get("description")),
                    source_url=url,
                    publisher=publisher or "npm",
                    license_id=license_id,
                    revision=version,
                    updated_at=_text(package.get("date"), 100) or None,
                    trust_flags=flags,
                    metadata={
                        "version": version,
                        "scope": _text(package.get("scope"), 100),
                        "keywords": [_text(value, 100) for value in keywords[:30]],
                    },
                )
            )
        return tuple(candidates)


class HuggingFaceModelProvider:
    """Search public Hugging Face models and retain their immutable commit SHA."""

    provider_id = "huggingface.models"
    supported_kinds = (ResourceKind.MODEL,)
    endpoint = "https://huggingface.co/api/models"

    def __init__(
        self,
        *,
        token: str | None = None,
        http_client: JsonHttpClient | None = None,
        timeout_seconds: int = 15,
    ) -> None:
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be between 1 and 60")
        if token is not None and (not isinstance(token, str) or not token.strip()):
            raise ValueError("token must be non-empty when provided")
        self.token = token
        self.http_client = http_client or UrllibJsonClient()
        self.timeout_seconds = timeout_seconds

    def search(self, query: ResourceQuery) -> tuple[ResourceCandidate, ...]:
        if ResourceKind.MODEL not in query.kinds:
            return ()
        parameters = urllib.parse.urlencode(
            {
                "search": query.query,
                "limit": query.limit_per_provider,
                "sort": "downloads",
                "direction": -1,
                "full": "true",
            }
        )
        headers = {"Accept": "application/json", "User-Agent": "OPMF/0.1"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        payload = self.http_client.get_json(
            f"{self.endpoint}?{parameters}",
            headers=headers,
            timeout_seconds=self.timeout_seconds,
        )
        if not isinstance(payload, list):
            raise ResourceProviderError(
                "Hugging Face returned an unsupported response"
            )

        license_names = {
            "mit": "MIT",
            "apache-2.0": "Apache-2.0",
            "bsd-2-clause": "BSD-2-Clause",
            "bsd-3-clause": "BSD-3-Clause",
            "cc0-1.0": "CC0-1.0",
            "cc-by-4.0": "CC-BY-4.0",
            "ofl-1.1": "OFL-1.1",
            "unlicense": "Unlicense",
        }
        candidates: list[ResourceCandidate] = []
        for item in payload:
            if not isinstance(item, Mapping):
                continue
            model_id = _text(item.get("id"), 200)
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", model_id):
                continue
            url = f"https://huggingface.co/{model_id}"
            tags = item.get("tags")
            if not isinstance(tags, list):
                tags = []
            license_id = None
            for tag in tags:
                if isinstance(tag, str) and tag.startswith("license:"):
                    raw_license = tag.removeprefix("license:")
                    license_id = license_names.get(raw_license.lower(), raw_license)
                    break
            revision = _text(item.get("sha"), 100) or None
            flags: list[str] = []
            if not license_id:
                flags.append("license_unknown")
            if not revision or not re.fullmatch(r"[0-9a-f]{40,64}", revision):
                revision = None
                flags.append("revision_unpinned")
            if item.get("gated") is not False and item.get("gated") is not None:
                flags.append("access_restricted")
            flags.append("model_card_not_reviewed")
            candidates.append(
                _candidate(
                    provider_id=self.provider_id,
                    kind=ResourceKind.MODEL,
                    title=model_id,
                    description=_text(item.get("pipeline_tag"), 500),
                    source_url=url,
                    publisher=model_id.split("/", 1)[0],
                    license_id=license_id,
                    revision=revision,
                    updated_at=_text(item.get("lastModified"), 100) or None,
                    trust_flags=tuple(flags),
                    metadata={
                        "downloads": item.get("downloads", 0),
                        "likes": item.get("likes", 0),
                        "pipeline_tag": _text(item.get("pipeline_tag"), 100),
                        "tags": [_text(tag, 100) for tag in tags[:30]],
                    },
                )
            )
        return tuple(candidates)


class BraveWebSearchProvider:
    """Search the wider web for documentation and API/tool references.

    Brave API access is optional and requires a host-owned API key. The key is
    never accepted in a user request or durable job payload.
    """

    provider_id = "brave.web"
    supported_kinds = (ResourceKind.DOCUMENTATION, ResourceKind.API_TOOL)
    endpoint = "https://api.search.brave.com/res/v1/web/search"

    def __init__(
        self,
        api_key: str,
        *,
        http_client: JsonHttpClient | None = None,
        timeout_seconds: int = 15,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Brave API key must be configured by the host")
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be between 1 and 60")
        self.api_key = api_key
        self.http_client = http_client or UrllibJsonClient()
        self.timeout_seconds = timeout_seconds

    def search(self, query: ResourceQuery) -> tuple[ResourceCandidate, ...]:
        requested = [kind for kind in query.kinds if kind in self.supported_kinds]
        candidates: list[ResourceCandidate] = []
        for kind in requested:
            suffix = (
                " official documentation"
                if kind is ResourceKind.DOCUMENTATION
                else " official API tool SDK integration"
            )
            parameters = urllib.parse.urlencode(
                {
                    "q": query.query + suffix,
                    "count": query.limit_per_provider,
                    "country": query.country,
                    "search_lang": query.search_language,
                    "safesearch": query.safe_search,
                }
            )
            payload = self.http_client.get_json(
                f"{self.endpoint}?{parameters}",
                headers={
                    "Accept": "application/json",
                    "X-Subscription-Token": self.api_key,
                    "User-Agent": "OPMF-Resource-Discovery/0.1",
                },
                timeout_seconds=self.timeout_seconds,
            )
            web = payload.get("web") if isinstance(payload, Mapping) else None
            results = web.get("results") if isinstance(web, Mapping) else None
            if not isinstance(results, list):
                raise ResourceProviderError(
                    "Brave Web Search returned an unsupported response"
                )
            for item in results:
                if not isinstance(item, Mapping):
                    continue
                url = _https_url(item.get("url"))
                title = _text(item.get("title"), 200)
                if not url or not title:
                    continue
                host = urlsplit(url).hostname or "unknown"
                candidates.append(
                    _candidate(
                        provider_id=self.provider_id,
                        kind=kind,
                        title=title,
                        description=_text(item.get("description")),
                        source_url=url,
                        publisher=host,
                        updated_at=_text(item.get("page_age"), 100) or None,
                        trust_flags=("license_unknown", "source_not_reviewed"),
                        metadata={
                            "language": _text(item.get("language"), 30),
                            "subtype": _text(item.get("subtype"), 100),
                        },
                    )
                )
        return tuple(candidates)


class BraveImageSearchProvider:
    """Discover design-asset source pages and image URLs without downloading them."""

    provider_id = "brave.images"
    supported_kinds = (ResourceKind.DESIGN_ASSET,)
    endpoint = "https://api.search.brave.com/res/v1/images/search"

    def __init__(
        self,
        api_key: str,
        *,
        http_client: JsonHttpClient | None = None,
        timeout_seconds: int = 15,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Brave API key must be configured by the host")
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be between 1 and 60")
        self.api_key = api_key
        self.http_client = http_client or UrllibJsonClient()
        self.timeout_seconds = timeout_seconds

    def search(self, query: ResourceQuery) -> tuple[ResourceCandidate, ...]:
        if ResourceKind.DESIGN_ASSET not in query.kinds:
            return ()
        parameters = urllib.parse.urlencode(
            {
                "q": query.query,
                "count": min(query.limit_per_provider, 20),
                "country": query.country,
                "search_lang": query.search_language,
                "safesearch": "strict",
            }
        )
        payload = self.http_client.get_json(
            f"{self.endpoint}?{parameters}",
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": self.api_key,
                "User-Agent": "OPMF-Resource-Discovery/0.1",
            },
            timeout_seconds=self.timeout_seconds,
        )
        results = payload.get("results") if isinstance(payload, Mapping) else None
        if not isinstance(results, list):
            raise ResourceProviderError(
                "Brave Image Search returned an unsupported response"
            )

        candidates: list[ResourceCandidate] = []
        for item in results:
            if not isinstance(item, Mapping):
                continue
            page_url = _https_url(item.get("url"))
            if not page_url:
                continue
            properties = item.get("properties")
            if not isinstance(properties, Mapping):
                properties = {}
            image_url = _https_url(properties.get("url"))
            thumbnail = item.get("thumbnail")
            if not isinstance(thumbnail, Mapping):
                thumbnail = {}
            thumbnail_url = _https_url(thumbnail.get("src"))
            host = urlsplit(page_url).hostname or "unknown"
            metadata: dict[str, object] = {}
            if image_url:
                metadata["asset_url"] = image_url
            if thumbnail_url:
                metadata["thumbnail_url"] = thumbnail_url
            for source, target in (
                (properties.get("width"), "width"),
                (properties.get("height"), "height"),
                (item.get("confidence"), "confidence"),
                (item.get("page_fetched"), "page_fetched"),
            ):
                if isinstance(source, (int, float, str)) and not isinstance(
                    source, bool
                ):
                    metadata[target] = source
            candidates.append(
                _candidate(
                    provider_id=self.provider_id,
                    kind=ResourceKind.DESIGN_ASSET,
                    title=_text(item.get("title"), 200) or "Untitled design asset",
                    description=(
                        f"Image result from {host}; source usage rights are unverified."
                    ),
                    source_url=page_url,
                    publisher=host,
                    trust_flags=(
                        "license_unknown",
                        "usage_rights_not_verified",
                        "asset_not_downloaded",
                    ),
                    metadata=metadata,
                )
            )
        return tuple(candidates)


def create_default_resource_providers(
    *,
    github_token: str | None = None,
    huggingface_token: str | None = None,
    brave_api_key: str | None = None,
    http_client: JsonHttpClient | None = None,
) -> tuple[ResourceSearchProvider, ...]:
    """Build provider adapters; paid/credentialed sources stay opt-in."""
    providers: list[ResourceSearchProvider] = [
        GitHubRepositoryProvider(token=github_token, http_client=http_client),
        NpmPackageProvider(http_client=http_client),
        HuggingFaceModelProvider(token=huggingface_token, http_client=http_client),
    ]
    if brave_api_key:
        providers.extend(
            (
                BraveWebSearchProvider(brave_api_key, http_client=http_client),
                BraveImageSearchProvider(brave_api_key, http_client=http_client),
            )
        )
    return tuple(providers)
