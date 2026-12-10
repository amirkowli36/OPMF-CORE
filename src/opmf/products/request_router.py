"""Automatic routing from natural-language product requests to builds or discovery."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from opmf.products.factory import ProductBuildFactory, ProductBuildResult
from opmf.products.planner import ProductIntentError
from opmf.resources import (
    ResourceDiscoveryReport,
    ResourceDiscoveryService,
    ResourceKind,
    ResourceQuery,
)


class ProductRequestRoutingError(ValueError):
    """A request cannot safely be routed to product building or resource search."""


@dataclass(frozen=True, slots=True)
class ProductRequestOutcome:
    """The result of either building a registered product or discovering resources."""

    request_id: str
    route: str
    product_result: ProductBuildResult | None = None
    discovery_report: ResourceDiscoveryReport | None = None

    def __post_init__(self) -> None:
        try:
            canonical_id = str(UUID(self.request_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("request_id must be a canonical UUID") from exc
        if canonical_id != self.request_id:
            raise ValueError("request_id must use canonical UUID formatting")
        if self.route not in {"registered_product", "resource_discovery"}:
            raise ValueError("route must be registered_product or resource_discovery")
        has_product = self.product_result is not None
        has_discovery = self.discovery_report is not None
        if has_product == has_discovery:
            raise ValueError("exactly one route result must be present")
        if self.route == "registered_product" and not has_product:
            raise ValueError("registered_product route requires a product result")
        if self.route == "resource_discovery" and not has_discovery:
            raise ValueError("resource_discovery route requires a discovery report")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "request_id": self.request_id,
            "route": self.route,
            "product_result": (
                self.product_result.to_dict()
                if self.product_result is not None
                else None
            ),
            "resource_report": (
                self.discovery_report.to_dict()
                if self.discovery_report is not None
                else None
            ),
        }


class ProductRequestCoordinator:
    """Route one natural-language request without asking for product internals.

    Registered profiles are composed and built. Requests for unknown product
    types automatically trigger read-only resource discovery across all configured
    resource categories. Ambiguous requests and recognized-but-unsupported
    capabilities are rejected rather than hidden by a discovery fallback.
    """

    DEFAULT_RESOURCE_KINDS = (
        ResourceKind.REPOSITORY,
        ResourceKind.DOCUMENTATION,
        ResourceKind.PACKAGE,
        ResourceKind.MODEL,
        ResourceKind.DESIGN_ASSET,
        ResourceKind.API_TOOL,
    )

    def __init__(
        self,
        factory: ProductBuildFactory,
        discovery: ResourceDiscoveryService,
        *,
        resource_kinds: tuple[ResourceKind, ...] = DEFAULT_RESOURCE_KINDS,
        discovery_limit_per_provider: int = 8,
    ) -> None:
        if not isinstance(factory, ProductBuildFactory):
            raise TypeError("factory must be a ProductBuildFactory")
        if not isinstance(discovery, ResourceDiscoveryService):
            raise TypeError("discovery must be a ResourceDiscoveryService")
        if (
            not isinstance(resource_kinds, tuple)
            or not resource_kinds
            or any(not isinstance(kind, ResourceKind) for kind in resource_kinds)
            or len(set(resource_kinds)) != len(resource_kinds)
        ):
            raise ValueError("resource_kinds must be a non-empty unique tuple")
        if (
            isinstance(discovery_limit_per_provider, bool)
            or not isinstance(discovery_limit_per_provider, int)
            or not 1 <= discovery_limit_per_provider <= 20
        ):
            raise ValueError("discovery_limit_per_provider must be between 1 and 20")
        self.factory = factory
        self.discovery = discovery
        self.resource_kinds = resource_kinds
        self.discovery_limit_per_provider = discovery_limit_per_provider

    def handle(
        self,
        request_text: str,
        *,
        request_id: str | None = None,
    ) -> ProductRequestOutcome:
        """Build registered products or automatically discover resources otherwise."""
        stable_id = request_id if request_id is not None else str(uuid4())
        try:
            canonical_id = str(UUID(stable_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("request_id must be a canonical UUID") from exc
        if canonical_id != stable_id:
            raise ValueError("request_id must use canonical UUID formatting")

        try:
            plan = self.factory.intent_planner.plan(
                request_text,
                request_id=stable_id,
            )
        except ProductIntentError as exc:
            if exc.code != "unknown_product":
                raise
            if not isinstance(request_text, str) or len(request_text) > 400:
                raise ProductRequestRoutingError(
                    "unknown-product discovery requests must contain 1-400 "
                    "characters; shorten the request before searching"
                ) from exc
            report = self.discovery.search(
                ResourceQuery(
                    query=request_text,
                    kinds=self.resource_kinds,
                    limit_per_provider=self.discovery_limit_per_provider,
                )
            )
            return ProductRequestOutcome(
                request_id=stable_id,
                route="resource_discovery",
                discovery_report=report,
            )

        result = self.factory.build_plan(plan)
        return ProductRequestOutcome(
            request_id=stable_id,
            route="registered_product",
            product_result=result,
        )
