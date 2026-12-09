# Resource discovery and controlled integration

## Purpose

OPMF should search for tools and implementation resources from a natural-language
product request rather than requiring the requester to find repositories, packages,
API documentation, model cards, or design assets manually.

Milestone 13 adds a source-agnostic discovery service with these initial providers:

| Provider | Resource kinds | Authentication |
| --- | --- | --- |
| GitHub REST repository search | Repositories | Public search works without a token; a host-owned token can raise rate limits |
| npm registry search | Packages | No token for public packages |
| Hugging Face Hub model API | AI models | Public model search works without a token |
| Brave Web Search | Documentation and API/tool references | Optional host-owned API key |
| Brave Image Search | Design asset source pages and image URLs | Optional host-owned API key |

GitHub's repository search endpoint accepts public searches without authentication.
Hugging Face documents the Hub APIs for listing and searching models. Brave provides
separate web and image search endpoints; both require the subscription token header.
See the official provider documentation linked below.

## Request path

1. An OPMF agent or trusted caller submits a short query and an allowlisted list of
   resource categories.
2. The `resource.discover` worker handler validates a strict, secret-free payload.
3. `ResourceDiscoveryService` calls only host-registered providers that support
   one of the requested categories.
4. Provider adapters normalize untrusted responses into immutable
   `ResourceCandidate` records.
5. The discovery report includes candidates, provider failures, license/revision
   signals, and explicit review flags.
6. A host can later pass a candidate and machine-produced validation evidence to
   `ResourceIntegrationGate`. Only complete evidence can produce an integration
   proposal.

Example direct use:

~~~python
import os

from opmf.resources import (
    ResourceDiscoveryService,
    ResourceKind,
    ResourceQuery,
    create_default_resource_providers,
)

providers = create_default_resource_providers(
    github_token=os.getenv("OPMF_GITHUB_TOKEN"),
    huggingface_token=os.getenv("OPMF_HUGGINGFACE_TOKEN"),
    brave_api_key=os.getenv("OPMF_BRAVE_API_KEY"),  # Optional
)
discovery = ResourceDiscoveryService(providers)

report = discovery.search(
    ResourceQuery(
        query="restaurant website React menu ordering",
        kinds=(
            ResourceKind.REPOSITORY,
            ResourceKind.PACKAGE,
            ResourceKind.MODEL,
            ResourceKind.DOCUMENTATION,
            ResourceKind.API_TOOL,
            ResourceKind.DESIGN_ASSET,
        ),
        limit_per_provider=8,
        country="ALL",
        search_language="en",
        safe_search="strict",
    )
)

print(report.status)
for candidate in report.candidates:
    print(candidate.kind.value, candidate.title, candidate.source_url)
    print(candidate.license_id, candidate.revision, candidate.trust_flags)
~~~

The durable worker handler is created with a host-configured discovery service:

~~~python
from opmf.integrations.resource_jobs import create_resource_discovery_handler
from opmf.integrations.worker import Worker

resource_handler = create_resource_discovery_handler(discovery)

worker = Worker(
    jobs,
    handlers={
        "resource.discover": resource_handler,
        # Other independently configured host-owned handlers go here.
    },
    worker_id="opmf-resource-worker",
)
~~~

The queue payload contains only `request_id`, `query`, and `kinds`. API keys,
provider endpoints, network settings, and allowlists are injected by the host.
The AgentOS job toolkit must explicitly allowlist `resource.discover` before an
agent can enqueue this job type.

## Trust and integration boundary

Search results are leads, not trusted dependencies. Current providers return metadata
only. They do not download archives, execute code, install dependencies, copy images,
or modify the capability registry.

Every candidate carries a stable provenance-derived ID, provider, source page,
publisher, declared license (when available), revision (when available), update date,
metadata, and trust flags. Nested metadata is immutable. An unknown license or
unpinned repository branch is marked, not silently treated as safe.

`ResourceIntegrationGate` requires host-produced evidence for:

- exact immutable source revision or exact package version;
- a SHA-256 hash of the staged content;
- an allowlisted license ID;
- a SHA-256 hash for the generated SBOM;
- successful security scanning and sandbox tests;
- sandbox networking disabled;
- verified source provenance.

The gate creates a reviewable `ResourceIntegrationProposal`; it does not directly
register a capability or mutate `main`. The next integration milestone will add
bounded source staging, license/manifest inspection, dependency vulnerability
scanning, SBOM generation, no-network sandbox evaluation, and Git branch/PR creation.
A production merge/deployment must remain behind the repository's CI and release
approval controls.

## Limits of the first discovery version

- GitHub search results identify the default branch but do not pin it to a commit.
  The candidate is therefore marked `revision_unpinned`; it must be resolved to a
  commit SHA before source staging.
- Hugging Face model candidates retain the reported commit SHA, but model cards,
  access restrictions, runtime compatibility, model licenses, and weight provenance
  still require review.
- npm candidates pin the published package version, but package contents and
  transitive dependencies are not downloaded or installed.
- Brave web results identify source pages. Brave image results retain the source page
  and, when available, the original image URL and dimensions. The image bytes are not
  downloaded, and usage rights are explicitly unverified.
- Brave providers are optional and require a host-managed API key. The base
  GitHub/npm/Hugging Face providers do not require credentials for public search.
- The first version does not search every website, catalog, marketplace, model
  provider, or asset repository. New adapters can implement the
  `ResourceSearchProvider` protocol without changing the discovery coordinator.

No API key should be committed to the repository, written to a job payload, or
exposed to a model as ordinary prompt text.

## Official provider references

- GitHub repository search: https://docs.github.com/en/rest/search/search
- Hugging Face Hub search: https://huggingface.co/docs/huggingface_hub/guides/search
- Brave Web Search: https://api-dashboard.search.brave.com/api-reference/web/search/get
- Brave Image Search: https://api-dashboard.search.brave.com/api-reference/images/image_search
