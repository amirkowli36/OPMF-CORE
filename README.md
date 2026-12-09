# OPMF-Core

**Open-source Progressive Machine Framework**

OPMF is an independent, modular framework for controlled experimentation with systems that improve through candidate generation, evaluation, selection, and recorded evidence.

## Current status

**Milestone 14: unified natural-language product routing, capability composition, and resource discovery.** OPMF now exposes the pinned OpenEvolve engine through a fixed-configuration Agno Toolkit, persists completed code-evolution summaries in a dedicated PostgreSQL table, and records start/result audit events. The agent can start a configured run and inspect its stored result, but cannot change paths, model configuration, Docker settings, or iteration budget.

The worker stage adds PostgreSQL-backed idempotent jobs, atomic lease claims, heartbeat renewal, bounded retries, expiry recovery, and allowlisted AgentOS job submission/status tools. Host-configured ARSI/OpenEvolve handlers and the customer.generate product handler are registered. The delivery model is at-least-once, so handlers must be idempotent.

The ARSI integration is verified against the public `amirkowli36/arsi` source checkout by running its credential-free minimal experiment through the OPMF bridge in CI. PostgreSQL persistence is tested against a real PostgreSQL 16 service. These tests prove persistence and integration behavior, not real-model quality improvement or autonomous production self-modification.

## Safety-first design

- Candidate values in the OPMF numeric optimizer are data, not executable source code.
- Candidate-supplied code is never executed by the numeric evolution engine.
- The Docker sandbox never falls back to host execution.
- The sandbox is defense-in-depth, not a guarantee against container escapes.
- Untrusted evaluation workloads must not be run on a developer's personal machine or a shared production host.
- ARSI runs as a separate Node.js process in a caller-selected workspace.
- ARSI Recipes must define their own operation, evaluation, and elapsed-time budgets; OPMF adds a separate process timeout.
- The bridge never invokes a shell and confines Recipe and plugin paths to the configured ARSI workspace.
- The Agno Toolkit exposes only three fixed operations and imposes owner-configured timeouts.
- When audit storage is enabled, a start event must persist before an ARSI or OpenEvolve operation begins.
- OpenEvolve's AgentOS Toolkit exposes only run-by-ID and show-by-ID; it does not expose file editing, Git, merge, or deployment actions.
- No autonomous scheduler, model provider, or self-modifying deployment is enabled implicitly.
- Job payloads must not contain credentials; workers run only host-registered handlers and never execute model-supplied shell commands.
- Production changes require tests, review, explicit human approval, and rollback.

## Quick start

Create a trusted evaluator for the objective you want to optimize:

~~~python
from opmf.core import EvaluationResult
from opmf.evolution import EvolutionConfig, EvolutionEngine
from opmf.memory import JsonlHistoryStore


class SphereObjective:
    def evaluate(self, parameters):
        score = sum(value * value for value in parameters.values())
        return EvaluationResult(score=score)


config = EvolutionConfig(
    bounds={"x": (-5.0, 5.0), "y": (-5.0, 5.0)},
    population_size=8,
    generations=20,
    mutation_sigma=0.15,
    seed=42,
    max_evaluations=161,
)

result = EvolutionEngine(config).run(
    initial_parameters={"x": 4.0, "y": -3.0},
    evaluator=SphereObjective(),
)

print(result.best_candidate.parameters)
print(result.best_evaluation.score)
JsonlHistoryStore("data/experiments.jsonl").save(result)
~~~

## Agno runtime adapter

Install the optional runtime dependency:

~~~bash
python -m pip install -e ".[runtime]"
~~~

Build an AgentOS application with an explicitly configured database:

~~~python
from agno.agent import Agent
from agno.db.sqlite import SqliteDb
from opmf.integrations.agno_runtime import create_agent_os_app

database = SqliteDb(db_file="data/agentos.db")
agent = Agent(name="OPMF controller", tools=[], db=database)

app = create_agent_os_app(
    agents=[agent],
    db=database,
    scheduler=False,
    mcp=False,
    tracing=False,
)
~~~

## PostgreSQL history, audit, and durable AgentOS

Install the PostgreSQL extra in addition to the runtime extra:

~~~bash
python -m pip install -e ".[runtime,postgres]"
~~~

Use one Agno PostgreSQL engine for AgentOS state, OPMF evolution history, and ARSI audit events:

~~~python
import os

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from opmf.integrations.arsi_bridge import ArsiClient
from opmf.integrations.agno_arsi import create_arsi_toolkit
from opmf.integrations.agno_runtime import create_agent_os
from opmf.memory.postgres import PostgresAuditStore, PostgresHistoryStore

database = PostgresDb(
    db_url=os.environ["OPMF_DATABASE_URL"],
    db_schema="opmf",
)
history = PostgresHistoryStore(
    engine=database.db_engine,
    schema=database.db_schema,
)
audit = PostgresAuditStore(
    engine=database.db_engine,
    schema=database.db_schema,
)

client = ArsiClient(
    command=("arsi",),
    workspace="./my-arsi-workspace",
    recipe_path="recipe.yaml",
    plugin_dirs=("plugins",),
    timeout_seconds=900,
)
toolkit = create_arsi_toolkit(
    client,
    max_run_seconds=900,
    audit_store=audit,
    actor_id="opmf-evolution-agent",
)
agent = Agent(
    name="OPMF evolution controller",
    tools=[toolkit],
    db=database,
    instructions="Inspect readiness before starting a bounded experiment.",
)

runtime = create_agent_os(
    agents=[agent],
    db=database,
    scheduler=True,
    durable_queue=True,
    max_concurrency=2,
)
app = runtime.get_app()

# After an OPMF EvolutionEngine run:
# history.save(run_result)
~~~

Supply an LLM model explicitly when configuring the Agent for interactive tool selection. The Recipe owns ARSI's evaluation/operation budgets. Scheduler and durable queue support are enabled here, but no recurring ARSI schedule is created automatically. See [PostgreSQL storage design](docs/architecture/postgres-storage.md).

Audit records contain operation, status, actor, experiment ID, duration, and selected non-sensitive metadata. They do not store raw stdout/stderr or credentials. If the start event cannot be written, the ARSI operation does not begin. If the completion event cannot be written, the start record remains and the outcome must be treated as uncertain until inspected. Configure database roles with only the required privileges; application-level append-only APIs are not a substitute for database permissions or backups.

## OpenEvolve code evolution

Install the pinned fork as an optional dependency and build the isolated evaluator image:

~~~bash
python -m pip install -e ".[openevolve]"
docker build -f docker/openevolve-evaluator.Dockerfile -t opmf-openevolve-evaluator:0.1.0 .
~~~

The evaluator image includes the pinned OpenEvolve package and its runtime dependencies. Add project-specific evaluation dependencies by deriving a new image from opmf-openevolve-evaluator:0.1.0. The image must already exist locally; OPMF does not pull images during a run.

Create a workspace containing an initial Python program, a trusted evaluation folder with evaluator.py and any fixtures, an OpenEvolve YAML config with at least one LLM model, and a separate output directory.

Example invocation:

~~~python
from opmf.integrations.openevolve import OpenEvolveClient
from opmf.sandbox import SandboxConfig

client = OpenEvolveClient(
    workspace="./workspace",
    sandbox_config=SandboxConfig(
        image="opmf-openevolve-evaluator:0.1.0",
        timeout_seconds=120,
        memory_limit="1g",
        cpu_limit=2.0,
    ),
)

result = client.run(
    initial_program="initial.py",
    evaluation_bundle="evaluation",
    evaluator_file="evaluator.py",
    config_file="configs/openevolve.yaml",
    iterations=30,
    run_id="first-benchmark",
)

print(result.best_score)
print(result.metrics)
print(result.best_code_path)
print(result.best_code_sha256)
~~~

The initial program, config, evaluation bundle, and output directory must remain inside the configured workspace. The evaluation bundle is copied for every candidate; environment files, virtual environments, Git directories, symlinks, and common dependency/build directories are not copied. The candidate and evaluator execute in a fresh Docker container with network disabled and the workspace mounted read-only. **The evaluator must launch the candidate as a separate subprocess and compute scores itself; do not import candidate code into the evaluator process.** An imported candidate can inspect or alter the evaluator's in-process state and forge a score. OpenEvolve itself runs outside that container so it can call the configured model provider and write checkpoints. The model API key is therefore available only to the host-side OpenEvolve process, not to the candidate container.

The v1 adapter accepts Python programs and numeric evaluation metrics. It retains the best candidate under the run output folder but never changes the original program, merges a branch, or deploys anything. See [OpenEvolve adapter design](docs/architecture/openevolve.md).

## Expose OpenEvolve through AgentOS and PostgreSQL

The toolkit exposes only two operations to the agent: run one host-configured evolution experiment using a supplied run ID, and read a previously persisted summary. Source paths, evaluator, model config, target score, output directory, Docker image, resource limits, and iteration count remain host-side settings.

Install the runtime and PostgreSQL extras:

~~~bash
python -m pip install -e ".[runtime,postgres,openevolve]"
~~~

Example host configuration:

~~~python
import os

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from opmf.integrations.agno_openevolve import create_openevolve_toolkit
from opmf.integrations.agno_runtime import create_agent_os
from opmf.integrations.openevolve import OpenEvolveClient
from opmf.memory.postgres import (
    PostgresAuditStore,
    PostgresOpenEvolveRunStore,
)
from opmf.sandbox import SandboxConfig

database = PostgresDb(
    db_url=os.environ["OPMF_DATABASE_URL"],
    db_schema="opmf",
)
run_store = PostgresOpenEvolveRunStore(
    engine=database.db_engine,
    schema=database.db_schema,
)
audit_store = PostgresAuditStore(
    engine=database.db_engine,
    schema=database.db_schema,
)

client = OpenEvolveClient(
    workspace="./workspace",
    sandbox_config=SandboxConfig(
        image="opmf-openevolve-evaluator:0.1.0",
        timeout_seconds=120,
        memory_limit="1g",
        cpu_limit=2.0,
    ),
)
toolkit = create_openevolve_toolkit(
    client,
    initial_program="initial.py",
    evaluation_bundle="evaluation",
    evaluator_file="evaluator.py",
    config_file="configs/openevolve.yaml",
    iterations=25,
    target_score=None,
    output_parent="openevolve-runs",
    run_store=run_store,
    audit_store=audit_store,
    actor_id="opmf-evolution-agent",
)

# Supply an application-configured Agno Model instance here.
agent = Agent(
    name="OPMF code evolution controller",
    model=configured_model,
    tools=[toolkit],
    db=database,
    instructions="Inspect existing run results before starting a new experiment.",
)
runtime = create_agent_os(
    agents=[agent],
    db=database,
    scheduler=False,
    durable_queue=False,
    tracing=True,
)
app = runtime.get_app()
~~~

The agent receives only \`run_code_evolution(run_id)\` and \`show_code_evolution(run_id)\`. The fixed iteration budget is capped at 1,000 by the toolkit factory. Every run writes a start event before execution, stores a versioned summary with SHA-256 integrity checking, then records a terminal audit event. Reusing an existing run ID is rejected; inspect the stored summary instead of rerunning it.

The stored summary contains score, metrics, best-candidate path and hash, and output directory. It does not duplicate candidate source code in PostgreSQL. Candidate code remains in the workspace output folder. The toolkit does not schedule recurring runs, change the input program, write Git branches, merge, or deploy. Scheduler/worker orchestration and approval/rollback are separate stages.

See [OpenEvolve AgentOS integration](docs/architecture/openevolve-agentos.md).

## Durable job intake and worker

Install the runtime and PostgreSQL extras:

~~~bash
python -m pip install -e ".[runtime,postgres]"
~~~

Create a PostgreSQL-backed job store and expose only explicitly allowlisted job types to AgentOS:

~~~python
from opmf.integrations.agno_jobs import create_job_toolkit
from opmf.integrations.worker import Worker
from opmf.memory.postgres import PostgresJobStore

jobs = PostgresJobStore(
    engine=database.db_engine,
    schema=database.db_schema,
)
job_tools = create_job_toolkit(
    jobs,
    allowed_job_types={"self.evolve", "customer.generate"},
    max_attempts=3,
    audit_store=audit_store,
)

# Add job_tools to the host-configured Agent's tools.
# Register actual implementations in the separate worker process:
worker = Worker(
    jobs,
    handlers={
        "self.evolve": run_approved_evolution_task,
        "customer.generate": build_customer_product,
    },
    worker_id="opmf-worker-01",
    lease_seconds=300,
    retry_delay_seconds=30,
)
~~~

Run the worker under a process supervisor and pass it a threading.Event that is set during graceful shutdown. The handler functions above are host-owned application code, not generated dynamically by the model. The current milestone supplies the queue, leases, retries, recovery, and AgentOS submit/show interface. ARSI and OpenEvolve job handlers are described below; the customer product factory remains a subsequent integration.

Jobs are idempotent by key and claimed using PostgreSQL row locks. A worker renews its lease during long-running tasks. Expired jobs can be reclaimed, and jobs stop retrying at their configured attempt limit. Delivery is **at-least-once**, not exactly-once: a process can finish an external side effect and crash before committing success. Handlers must therefore use stable operation IDs/idempotency keys for external APIs. Job payloads are limited to JSON objects and must contain references to secrets, never API keys or passwords. The worker only dispatches host-registered handlers; it does not execute arbitrary shell commands or code supplied in a job payload.

## Evolution jobs on the durable worker

The worker can now dispatch two host-configured evolution job types. The model supplies only a stable ID; source paths, ARSI Recipe, OpenEvolve config, evaluator, iteration budget, and Docker limits stay fixed in host code.

~~~python
from opmf.integrations.agno_jobs import create_job_toolkit
from opmf.integrations.job_handlers import (
    create_arsi_run_handler,
    create_openevolve_run_handler,
)

job_tools = create_job_toolkit(
    jobs,
    allowed_job_types={"arsi.run", "openevolve.run", "customer.generate"},
    max_attempts=3,
    max_attempts_by_type={
        "arsi.run": 1,
        "openevolve.run": 1,
    },
    audit_store=audit_store,
)

worker = Worker(
    jobs,
    handlers={
        "arsi.run": create_arsi_run_handler(
            arsi_client,
            timeout_seconds=900,
            audit_store=audit_store,
        ),
        "openevolve.run": create_openevolve_run_handler(
            openevolve_client,
            initial_program="src/opmf/core/engine.py",
            evaluation_bundle="benchmarks/core",
            evaluator_file="evaluator.py",
            config_file="configs/openevolve.yaml",
            iterations=25,
            run_store=openevolve_store,
            audit_store=audit_store,
        ),
        # customer.generate remains a host-implemented handler.
    },
    worker_id="opmf-worker-01",
)
~~~

ARSI and OpenEvolve handlers require a deterministic idempotency key (arsi:<experiment_id> or openevolve:<run_id>) and a payload containing only the matching ID. They require max_attempts=1: ARSI is not resumed automatically after an uncertain run, and OpenEvolve refuses to overwrite an existing output directory without a persisted summary. A previously saved OpenEvolve summary is returned without rerunning the engine. Recovery from a partial/uncertain run is an explicit inspection task, not a blind retry.

Per-type attempt limits let safe customer build handlers use a bounded retry count while preserving one-shot behavior for evolution operations. No actual model-provider call is made by importing or configuring these handlers; a run uses only the model endpoint already defined in the host-owned ARSI Recipe or OpenEvolve config. Keep those provider settings host-controlled, and do not place credentials in job payloads.


## Customer product factory v1

The first product template is a self-hosted Telegram AI support bot. OPMF packages a standalone project containing its Python source, test suite, `.env.example`, `.gitignore`, Dockerfile, Compose file, installation guide, manifest, ZIP and SHA-256 release report.

The customer supplies their Telegram token, model-provider API key/model, server and all usage and hosting charges. These credentials do not enter the OPMF order payload, generated source or release archive. The customer creates `.env` on their own server after delivery.

The worker's `customer.generate` handler accepts only metadata: UUID request ID, registered product type, project slug, display name and description. It rejects extra fields such as API keys, bot tokens, endpoint URLs, shell commands and customer-selected output paths.

The factory uses a host-configured template and output directory, runs the generated project's standard-library tests in a network-isolated Docker sandbox, creates a per-file hash manifest, builds and checks the ZIP, then returns its path and checksum. Identical repeat requests reuse the validated release. Conflicting metadata, incomplete releases, corrupt reports, symlinks or checksum mismatches fail closed.

The first version is template-based. It does not yet generate arbitrary bespoke code from a customer prompt, integrate Instagram, or deploy onto customer servers. The customer configures `.env` and runs the supplied Docker Compose commands on their own host. This version does not guarantee exactly-once model billing after a crash around Telegram update acknowledgement.

## ARSI bridge and Agno tools

ARSI is a separate Node.js application, not a Python library dependency. Install and build the ARSI checkout with Node.js 24.x and pnpm 11.22.0 as described in the [ARSI setup guide](https://github.com/amirkowli36/arsi/blob/master/docs/users/getting-started.md). The bridge exposes `doctor`, `run`, and `show`; the toolkit exposes the corresponding bounded operations to AgentOS.

See [ARSI bridge design](docs/architecture/arsi-bridge.md) and [Agno integration notes](docs/architecture/agno-runtime.md).

## Sandbox example

The Docker image must already be present locally. The runner does not pull images during execution.

~~~python
from opmf.sandbox import DockerSandboxRunner

result = DockerSandboxRunner().run(
    ["python", "-I", "candidate.py"],
    workspace="./candidate-workspace",
)
print(result.return_code, result.stdout, result.stderr)
~~~

See [sandbox security notes](docs/architecture/sandbox.md).

## Repository layout

- src/opmf/core: immutable candidate, evaluation, and run models
- src/opmf/evolution: configuration, mutation, selection, and engine
- src/opmf/evaluation: evaluator protocol
- src/opmf/products: versioned customer template, isolated validation and release packaging
- src/opmf/memory: JSONL and PostgreSQL history, durable job storage, OpenEvolve run summaries, audit event contracts
- src/opmf/sandbox: Docker-backed isolated command runner
- src/opmf/agents: reserved for agent integrations
- src/opmf/integrations: optional Agno, ARSI, OpenEvolve, and durable worker adapters
- tests: automated regression and integration smoke tests
- docs: architecture and development notes
- research: reference-project and license audits

## Development

Python 3.11 or newer.

~~~bash
python -m pip install -e ".[dev,runtime,postgres,openevolve]"
python -m pytest -q
python -m ruff check .
~~~

See [the architecture outline](docs/architecture/overview.md) and [reference-project register](research/reference-projects.md).


## Natural-language product planning and capability composition

The product factory now accepts a natural-language request for a product profile that
is already registered in OPMF. The first planner recognizes Persian and English
Instagram and Telegram bot requests, resolves each request to a host-owned profile,
and composes the profile's default capabilities in dependency order.

~~~python
from opmf.products import ProductBuildFactory, DockerProductValidator

factory = ProductBuildFactory(
    "./releases",
    validator=DockerProductValidator(),
)

result = factory.build_from_request(
    "یک ربات اینستاگرامی برای مدیریت دایرکت‌ها بساز",
)
print(result.product_type)
print(result.capabilities)
print(result.archive_path)
~~~

Every generated package contains `opmf-capabilities.json`, a machine-readable
record of its selected profile and composed capabilities. The
`opmf-product.json` and release report also record the blueprint and its
fingerprint. The factory revalidates a supplied plan against the host registry
and rejects request-ID reuse for a different product or capability blueprint.
The durable worker exposes the same route through the
`customer.request` job handler; its payload is limited to a stable request ID
and natural-language request text.

This is a controlled first version, not an unrestricted autonomous builder.
Intent recognition is currently deterministic and only supports registered
Instagram and Telegram bot profiles. Unknown or ambiguous requests are rejected
rather than mapped to an unrelated template. The Instagram v1 profile currently
describes the existing inbound-DM support template; comment-triggered private
replies and other not-yet-implemented features are not advertised as included.

The next planned stage is a resource-discovery and integration pipeline for
GitHub repositories, official API documentation, libraries, design assets, and
models. External material must be staged, attributed, license/security checked,
dependency-pinned, and evaluated in an isolated environment before a capability
can be registered. Search results or model-generated code must never be copied
directly into the production core or merged into `main` without verification.


## Multi-source resource discovery

OPMF can search host-configured resource catalogs for repositories, packages, AI
models, documentation/API tools, and design assets. The first adapters cover GitHub
repository search, npm package search, Hugging Face model search, and optional Brave
web/image search. Search results are normalized into provenance-aware candidates and
returned as a durable `resource.discover` job result.

~~~python
import os

from opmf.resources import (
    ResourceDiscoveryService,
    ResourceKind,
    ResourceQuery,
    create_default_resource_providers,
)

discovery = ResourceDiscoveryService(
    create_default_resource_providers(
        github_token=os.getenv("OPMF_GITHUB_TOKEN"),
        huggingface_token=os.getenv("OPMF_HUGGINGFACE_TOKEN"),
        brave_api_key=os.getenv("OPMF_BRAVE_API_KEY"),  # Optional
    )
)
report = discovery.search(
    ResourceQuery(
        query="restaurant website React menu",
        kinds=(
            ResourceKind.REPOSITORY,
            ResourceKind.PACKAGE,
            ResourceKind.MODEL,
            ResourceKind.DOCUMENTATION,
            ResourceKind.API_TOOL,
            ResourceKind.DESIGN_ASSET,
        ),
        limit_per_provider=8,
    )
)
~~~

The durable handler is created with a host-configured service using
`create_resource_discovery_handler(discovery)`. Add the handler to the worker's
host-owned handler map and explicitly allowlist `resource.discover` in the AgentOS
job toolkit. Its payload accepts only a request ID, query, and category list; provider
credentials never come from the agent.

This milestone is discovery, not unrestricted self-installation. Providers return
metadata and source links without downloading, installing, or executing content.
A separate evidence gate requires an immutable revision, SHA-256 content hash,
allowlisted license, SBOM hash, verified provenance, security scan, and passing
no-network sandbox tests before it can produce a reviewable integration proposal.
The proposal does not edit `main` or deploy anything. Source staging, dependency
scanning, sandbox evaluation, and automatic PR creation are the next integration
stage. See [Resource discovery and controlled integration](docs/architecture/resource-discovery.md).


## Unified autonomous product requests

A single request entry point now routes known product profiles to the product factory
and unknown product types to resource discovery automatically:

~~~python
from opmf.products import ProductBuildFactory, ProductRequestCoordinator
from opmf.products.validation import DockerProductValidator
from opmf.resources import (
    ResourceDiscoveryService,
    create_default_resource_providers,
)

factory = ProductBuildFactory("./releases", validator=DockerProductValidator())
discovery = ResourceDiscoveryService(create_default_resource_providers())
coordinator = ProductRequestCoordinator(factory, discovery)

outcome = coordinator.handle(
    "یک وب‌سایت برای رستوران با منو و سفارش آنلاین بساز"
)
print(outcome.route)
print(outcome.to_dict())
~~~

- Registered Telegram and Instagram profiles are composed and built as complete
  baseline bundles without the requester enumerating their standard capabilities.
- Unknown requests automatically search all configured resource categories:
  GitHub repositories, official documentation, npm packages, Hugging Face models,
  design assets, and API/tool references.
- Ambiguous requests and recognized-but-unimplemented capabilities are rejected;
  they are not disguised as successful builds or silently routed elsewhere.
- The durable worker route is `customer.autonomous_request`, registered through
  `create_autonomous_customer_request_handler(factory, discovery)`. Its payload
  contains only a request UUID and request text. The host must allowlist the job type
  in its AgentOS job toolkit and keep provider credentials in host configuration.

Unknown-product routing currently returns a provenance-aware discovery report. It
does not yet download, install, or integrate the discovered resources into the core.
Automatic integration remains gated on source staging, immutable revision pinning,
license/dependency/security review, SBOM generation, no-network sandbox testing,
ARSI/OpenEvolve evaluation, and a reviewable Git pull request. See
[Product intelligence](docs/architecture/product-intelligence.md).


### Expose the single request tool to an Agno agent

~~~python
from agno.agent import Agent
from opmf.integrations.agno_jobs import create_product_request_toolkit

product_requests = create_product_request_toolkit(jobs)
agent = Agent(
    name="OPMF product builder",
    tools=[product_requests],
    instructions=(
        "For every user request to create a product, call request_product. "
        "Inspect the returned job using show_job and do not claim completion "
        "until its result is successful."
    ),
)
~~~

The toolkit creates the request UUID and idempotency key automatically. The host
worker registers `create_autonomous_customer_request_handler(factory, discovery)`
for `customer.autonomous_request`; the worker then builds a known product or
searches resources for an unknown product. The one-tool intake accepts 1-400
printable characters and never accepts secrets, custom endpoints, or dependencies.
