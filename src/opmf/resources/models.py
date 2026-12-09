"""Typed, provenance-aware contracts for resource discovery."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from urllib.parse import urlsplit


class ResourceKind(str, Enum):
    """Supported external resource categories."""

    REPOSITORY = "repository"
    DOCUMENTATION = "documentation"
    PACKAGE = "package"
    MODEL = "model"
    DESIGN_ASSET = "design_asset"
    API_TOOL = "api_tool"


class ResourceQueryError(ValueError):
    """A resource search request violates the bounded query contract."""


@dataclass(frozen=True, slots=True)
class ResourceQuery:
    """A bounded request for one or more categories of external resources."""

    query: str
    kinds: tuple[ResourceKind, ...]
    limit_per_provider: int = 10
    country: str = "ALL"
    search_language: str = "en"
    safe_search: str = "strict"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.query, str)
            or not self.query.strip()
            or len(self.query) > 400
            or any(ord(char) < 32 for char in self.query)
        ):
            raise ResourceQueryError("query must contain 1-400 printable characters")
        if (
            not isinstance(self.kinds, tuple)
            or not self.kinds
            or any(not isinstance(kind, ResourceKind) for kind in self.kinds)
        ):
            raise ResourceQueryError(
                "kinds must be a non-empty tuple of ResourceKind"
            )
        if len(set(self.kinds)) != len(self.kinds):
            raise ResourceQueryError("resource kinds must be unique")
        if (
            isinstance(self.limit_per_provider, bool)
            or not isinstance(self.limit_per_provider, int)
            or not 1 <= self.limit_per_provider <= 20
        ):
            raise ResourceQueryError("limit_per_provider must be between 1 and 20")
        if (
            not isinstance(self.country, str)
            or not re.fullmatch(r"(?:ALL|[A-Z]{2})", self.country)
        ):
            raise ResourceQueryError(
                "country must be ALL or a two-letter country code"
            )
        if (
            not isinstance(self.search_language, str)
            or not re.fullmatch(r"[a-z]{2,3}(?:-[A-Z]{2})?", self.search_language)
        ):
            raise ResourceQueryError("search_language must be a valid language code")
        if self.safe_search not in {"strict", "moderate", "off"}:
            raise ResourceQueryError("safe_search must be strict, moderate, or off")

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "kinds": [kind.value for kind in self.kinds],
            "limit_per_provider": self.limit_per_provider,
            "country": self.country,
            "search_language": self.search_language,
            "safe_search": self.safe_search,
        }


def make_candidate_id(
    provider_id: str,
    kind: ResourceKind,
    source_url: str,
    revision: str | None,
) -> str:
    """Create a stable identifier for one source, category, and pinned revision."""
    key = "\n".join(
        (provider_id, kind.value, source_url, revision or "unresolved-revision")
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _freeze_json(value: object) -> object:
    if isinstance(value, dict):
        return MappingProxyType(
            {key: _freeze_json(item) for key, item in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze_json(item) for item in value)
    return value


def _thaw_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class ResourceCandidate:
    """An untrusted search result with explicit source and verification metadata."""

    candidate_id: str
    kind: ResourceKind
    title: str
    description: str
    source_url: str
    provider_id: str
    publisher: str
    license_id: str | None = None
    revision: str | None = None
    updated_at: str | None = None
    trust_flags: tuple[str, ...] = ()
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ResourceKind):
            raise TypeError("kind must be a ResourceKind")
        if (
            not isinstance(self.title, str)
            or not self.title.strip()
            or len(self.title) > 200
        ):
            raise ValueError("title must contain 1-200 characters")
        if not isinstance(self.description, str) or len(self.description) > 2_000:
            raise ValueError("description must be at most 2000 characters")
        if not isinstance(self.publisher, str) or len(self.publisher) > 200:
            raise ValueError("publisher must be at most 200 characters")
        if not isinstance(self.provider_id, str) or not re.fullmatch(
            r"[a-z][a-z0-9_.-]{1,63}", self.provider_id
        ):
            raise ValueError("provider_id must be a safe provider identifier")
        if not isinstance(self.source_url, str) or len(self.source_url) > 2_048:
            raise ValueError("source_url must be an HTTPS URL without credentials")
        parsed = urlsplit(self.source_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("source_url must be an HTTPS URL without credentials")
        if self.license_id is not None and (
            not isinstance(self.license_id, str) or len(self.license_id) > 100
        ):
            raise ValueError("license_id must be at most 100 characters")
        if self.revision is not None and (
            not isinstance(self.revision, str) or len(self.revision) > 200
        ):
            raise ValueError("revision must be at most 200 characters")
        if not isinstance(self.trust_flags, tuple) or len(
            set(self.trust_flags)
        ) != len(self.trust_flags):
            raise ValueError("trust_flags must be a tuple of unique identifiers")
        if any(
            not isinstance(flag, str)
            or not re.fullmatch(r"[a-z][a-z0-9_.-]{1,79}", flag)
            for flag in self.trust_flags
        ):
            raise ValueError("trust_flags must be unique safe identifiers")

        try:
            encoded = json.dumps(
                dict(self.metadata),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError("metadata must contain JSON-safe values") from exc
        if len(encoded) > 8_192:
            raise ValueError("metadata exceeds 8 KiB")
        object.__setattr__(self, "metadata", _freeze_json(json.loads(encoded)))
        expected_id = make_candidate_id(
            self.provider_id,
            self.kind,
            self.source_url,
            self.revision,
        )
        if self.candidate_id != expected_id:
            raise ValueError("candidate_id does not match the candidate provenance")

    def to_dict(self) -> dict[str, object]:
        return {
            "candidate_id": self.candidate_id,
            "kind": self.kind.value,
            "title": self.title,
            "description": self.description,
            "source_url": self.source_url,
            "provider_id": self.provider_id,
            "publisher": self.publisher,
            "license_id": self.license_id,
            "revision": self.revision,
            "updated_at": self.updated_at,
            "trust_flags": list(self.trust_flags),
            "metadata": _thaw_json(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class ProviderFailure:
    """A sanitized provider failure; credentials and raw response bodies are omitted."""

    provider_id: str
    error_type: str

    def to_dict(self) -> dict[str, str]:
        return {"provider_id": self.provider_id, "error_type": self.error_type}


@dataclass(frozen=True, slots=True)
class ResourceDiscoveryReport:
    """Combined discovery results, including partial-source failures."""

    query: ResourceQuery
    candidates: tuple[ResourceCandidate, ...]
    failures: tuple[ProviderFailure, ...]

    @property
    def status(self) -> str:
        if self.failures and not self.candidates:
            return "failed"
        if self.failures:
            return "partial"
        return "completed"

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "status": self.status,
            "query": self.query.to_dict(),
            "candidate_count": len(self.candidates),
            "candidates": [item.to_dict() for item in self.candidates],
            "failures": [item.to_dict() for item in self.failures],
        }
