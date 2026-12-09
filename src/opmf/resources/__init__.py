"""OPMF resource discovery and controlled integration primitives."""

from opmf.resources.models import (
    ProviderFailure,
    ResourceCandidate,
    ResourceDiscoveryReport,
    ResourceKind,
    ResourceQuery,
    ResourceQueryError,
    make_candidate_id,
)
from opmf.resources.policy import (
    ResourceIntegrationGate,
    ResourceIntegrationProposal,
    ResourceIntegrationRejected,
    ResourceValidationEvidence,
)
from opmf.resources.providers import (
    BraveImageSearchProvider,
    BraveWebSearchProvider,
    GitHubRepositoryProvider,
    HuggingFaceModelProvider,
    NpmPackageProvider,
    ResourceProviderError,
    ResourceSearchProvider,
    UrllibJsonClient,
    create_default_resource_providers,
)
from opmf.resources.service import ResourceDiscoveryService, parse_resource_kinds

__all__ = [
    "BraveImageSearchProvider",
    "BraveWebSearchProvider",
    "GitHubRepositoryProvider",
    "HuggingFaceModelProvider",
    "NpmPackageProvider",
    "ProviderFailure",
    "ResourceCandidate",
    "ResourceDiscoveryReport",
    "ResourceDiscoveryService",
    "ResourceIntegrationGate",
    "ResourceIntegrationProposal",
    "ResourceIntegrationRejected",
    "ResourceKind",
    "ResourceProviderError",
    "ResourceQuery",
    "ResourceQueryError",
    "ResourceSearchProvider",
    "ResourceValidationEvidence",
    "UrllibJsonClient",
    "create_default_resource_providers",
    "make_candidate_id",
    "parse_resource_kinds",
]
