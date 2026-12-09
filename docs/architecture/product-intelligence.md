# Product intent planning and capability composition

## Purpose

A product request should select a complete, host-defined product profile. The
requester should not have to enumerate every standard capability or know which
template files implement it.

Milestone 12 introduced a deterministic first version of this path. Milestone 14
adds a request coordinator that selects a registered product build or automatically
falls back to resource discovery for an unknown product type:

1. `ProductIntentPlanner` identifies one registered product type from a
   natural-language Persian or English request.
2. `CapabilityComposer` loads that product's host-owned profile, resolves
   required dependencies, and creates a stable dependency-ordered blueprint.
3. `ProductBuildFactory` validates the blueprint against its own registry,
   copies the registered template, writes capability metadata, executes the
   configured sandbox-backed validator, and creates a checksummed archive.
4. The durable `customer.request` handler exposes the same process to the
   existing worker queue using a stable request ID.
5. `ProductRequestCoordinator` routes registered products to the factory and
   unknown product types to resource discovery across repositories, documentation,
   packages, models, design assets, and API/tool references.
6. The durable `customer.autonomous_request` handler exposes this unified route
   through a strict, secret-free queue payload.

## Current profiles

The first planner recognizes these registered profiles:

- `telegram.ai_support`: Telegram long polling, AI support responses,
  conversation history, standard bot commands, and the forget command.
- `instagram.dm_support`: official inbound DM webhook handling, webhook
  signature validation, duplicate-safe inbox handling, AI support responses,
  bounded conversation history, the conservative response-window guard,
  automation disclosure, and the forget command.

The catalog describes only functionality present in the current templates.
For example, `instagram.comment_to_dm` is not registered yet because its
runtime implementation and its Meta permission/onboarding path have not been
implemented. The composer rejects it instead of placing a feature label in a
package that cannot perform the feature.

## Determinism and trust boundaries

- Product profiles, capability definitions, dependencies, template names,
  validators, and output locations are host-controlled.
- Natural-language text is treated as metadata. It never becomes a path,
  executable source, shell command, dependency specification, or credential.
- The first intent resolver is an auditable alias matcher, not an LLM. It
  rejects unknown or multi-channel requests.
- A product plan is checked again against the current capability registry
  before a build starts.
- The package includes `opmf-capabilities.json`; product and release
  manifests include the capability IDs, profile version, and plan fingerprint.
- Reusing a request ID for different metadata or a different blueprint fails.
- Product validation remains sandbox-backed and must report
  `status=passed` before the release archive is finalized.

## Next stage: resource discovery and controlled integration

The intended resource-discovery system will search multiple source classes:

- GitHub repositories and source packages for reusable implementations.
- Official platform documentation for supported APIs, permissions, and limits.
- Package registries for dependencies and integration libraries.
- Design asset libraries for icons, images, fonts, and UI components.
- Model and tool catalogs for eligible AI models and external services.

Discovery is not equivalent to trusting or installing the first search result.
Each candidate resource should have a durable record containing its source URL,
publisher, version or commit, content hash, license, retrieval time, dependency
metadata, and the capability it is intended to support.

Before integration, OPMF should:

1. Compare candidates for relevance, maintenance, compatibility, and license fit.
2. Inspect dependencies, release provenance, package ownership, install hooks,
   and known security findings.
3. Pin exact versions or commits and record a software bill of materials.
4. Stage source, assets, and configuration outside the production package.
5. Run static checks and project-specific tests in an isolated, network-restricted
   sandbox with no production credentials.
6. Generate an integration candidate and a reviewable Git branch or pull request.
7. Register the capability only after all required checks pass.

ARSI and OpenEvolve can help explore and improve candidate implementations,
but neither should be allowed to bypass source provenance, dependency review,
sandbox evaluation, or release gates. Production deployments and changes to
the OPMF core remain separate from candidate discovery and require an explicit
release decision.

This separation lets OPMF discover useful material autonomously without turning
the central core into an uncontrolled collector of arbitrary repositories,
code, binary assets, or model output.


## Unified autonomous request routing

Use `ProductRequestCoordinator` when one entry point should handle both known and
not-yet-registered product types:

~~~python
from opmf.products import ProductBuildFactory, ProductRequestCoordinator
from opmf.products.validation import DockerProductValidator
from opmf.resources import (
    ResourceDiscoveryService,
    create_default_resource_providers,
)

factory = ProductBuildFactory(
    "./releases",
    validator=DockerProductValidator(),
)
discovery = ResourceDiscoveryService(create_default_resource_providers())
coordinator = ProductRequestCoordinator(factory, discovery)

outcome = coordinator.handle(
    "یک وب‌سایت برای رستوران با منو و سفارش آنلاین بساز"
)
print(outcome.route)  # resource_discovery
print(outcome.to_dict())
~~~

A known Telegram or Instagram profile is composed and built automatically. An
unknown product type, such as a restaurant website, automatically launches a
read-only search across all configured resource categories. The result is a
candidate report, not a finished website and not a set of installed dependencies.
A known but unsupported capability (such as Instagram comment-triggered private
replies in the current Instagram template) and an ambiguous multi-product request
remain explicit errors; they do not silently fall back to unrelated resource search.

For background processing, configure the host-owned discovery providers and register
`create_autonomous_customer_request_handler(factory, discovery)` for the
`customer.autonomous_request` worker job. The AgentOS job toolkit must explicitly
allowlist that job type. The payload carries only a canonical request UUID and
natural-language request text; API keys, provider endpoints, and source policies
remain host configuration.

This coordinator completes automatic intent-to-discovery routing. Full source-to-core
integration is still a separate gated stage: candidate staging, immutable source
pinning, license and dependency review, SBOM/security checks, no-network sandbox
evaluation, ARSI/OpenEvolve-assisted adaptation, and creation of a reviewable PR.
Search results must never be copied directly into the production core.


## One-tool entry point for an Agno agent

The host can expose a single `request_product` tool instead of asking the agent to
construct a job type, payload, and idempotency key:

~~~python
from agno.agent import Agent
from opmf.integrations.agno_jobs import create_product_request_toolkit

product_requests = create_product_request_toolkit(jobs)
agent = Agent(
    name="OPMF product builder",
    tools=[product_requests],
    instructions=(
        "Use request_product for every user request to create a product. "
        "Inspect the returned job with show_job; do not claim completion "
        "until the worker reports success."
    ),
)
~~~

The toolkit queues `customer.autonomous_request` with a generated stable UUID.
The worker must register `create_autonomous_customer_request_handler(factory,
discovery)` for that job type. Once completed, the job result reports whether
OPMF built a registered product profile or routed an unknown product type into
resource discovery. The toolkit limits request text to 400 printable characters
so an unknown request is guaranteed to fit the first discovery-query contract.
