# OPMF Architecture

## Purpose

OPMF is an independent, modular framework for controlled experimentation with systems that improve through candidate generation, evaluation, selection, and recorded evidence.

## Implemented in evolution core v1

1. **Candidate model:** immutable, numeric parameter maps with generation and parent identifiers.
2. **Evaluation contract:** trusted evaluators return a finite objective score, optional numeric metrics, and pass/fail status.
3. **Mutation:** seeded Gaussian perturbation, clamped to explicit per-parameter bounds.
4. **Selection:** tournament parent choice and deterministic elitist survival.
5. **Resource limits:** fixed generation count and maximum evaluation budget.
6. **History:** complete run results can be appended to a versioned JSONL ledger.

## Implemented in sandbox adapter v1

1. **Explicit container runner:** executes an argv command in Docker, not in the host process.
2. **Isolation controls:** no network, read-only root filesystem and workspace, dropped capabilities, no-new-privileges.
3. **Resource controls:** timeout, CPU, memory, process, open-file, and file-size limits.
4. **Failure behavior:** missing Docker or daemon errors fail closed; there is no host-execution fallback.

The sandbox adapter is not yet connected to the evolution engine. See [Sandbox v1](sandbox.md) for limitations and operational requirements.

## Implemented in Agno runtime adapter v1

1. **Optional dependency:** Agno 3.3.2 is installed through the `runtime` extra; the base OPMF package remains importable without it.
2. **Lazy adapter:** OPMF creates an Agno AgentOS instance and FastAPI app only when the integration is called.
3. **Explicit capabilities:** scheduler, MCP, tracing, and authorization are configured by the caller.
4. **Bounded background execution:** durable queue support is opt-in and requires deployment-level database configuration.
5. **Verification:** CI installs Agno and constructs a real AgentOS FastAPI application using SQLite on Python 3.11 and 3.12, without model calls.

## Implemented in ARSI bridge v1

1. **Process boundary:** ARSI remains an independent Node.js application; OPMF invokes its CLI with an argv array and never uses a shell.
2. **Workspace confinement:** Recipe and plugin paths must resolve inside a pre-existing workspace.
3. **Bounded execution:** each CLI call has a strict wall-clock timeout and maximum combined stdout/stderr size.
4. **Protocol validation:** successful commands must return a JSON object; nonzero exit, timeout, missing executable, malformed JSON, and oversized output are distinct errors.
5. **Operations:** doctor, run, and show are exposed as typed Python calls. A run uses a caller-supplied stable experiment ID and optional resume flag.
6. **End-to-end verification:** CI builds ARSI with Node 24 and pnpm 11.22, then runs the deterministic credential-free minimal experiment through OPMF.

## Implemented in Agno + ARSI toolkit v1

1. **AgentOS tool surface:** a lazy Agno Toolkit exposes only `doctor_recipe`, `run_experiment`, and `show_experiment`.
2. **Owner-controlled bounds:** doctor, run, and show timeouts are fixed when the host constructs the toolkit; the model cannot increase them.
3. **Operational guidance:** the toolkit instructions require readiness checks, explicit experiment intent, post-run inspection, and evidence-based improvement claims.
4. **AgentOS verification:** CI creates an Agno Agent with the toolkit, constructs an AgentOS FastAPI app, and verifies all three tools are registered.

## Implemented in PostgreSQL persistence v1

1. **AgentOS state:** Agno's `PostgresDb` can back sessions, runs, memories, and other AgentOS state.
2. **Durable execution:** OPMF can explicitly enable Agno's scheduler and durable queue with a configured concurrency limit.
3. **Evolution history:** `PostgresHistoryStore` writes versioned `RunResult` documents with a canonical SHA-256 integrity digest.
4. **ARSI audit:** `PostgresAuditStore` stores append-only start/result events. The Agno Toolkit writes the start event before invoking ARSI and records the result afterward.
5. **Shared connection pool:** OPMF history and audit stores can reuse the same SQLAlchemy engine as Agno's `PostgresDb`.
6. **Real database verification:** CI uses PostgreSQL 16 to test history round-trips, duplicate-run rejection, digest mismatch detection, audit queries, and AgentOS durable queue/scheduler app construction.

This establishes PostgreSQL-backed persistence and a scheduler/queue-capable AgentOS runtime. It does not create a recurring ARSI schedule, a long-running evolution worker, or production self-modification automatically.

## Implemented in OpenEvolve adapter v1

1. **Pinned optional dependency:** OPMF installs the user's OpenEvolve fork at a fixed commit through the openevolve extra.
2. **Separate evolution interface:** OpenEvolve evolves Python source programs; it does not replace OPMF's numeric-parameter EvolutionEngine.
3. **Isolated candidate evaluation:** OPMF copies each generated candidate and a trusted evaluation bundle to a temporary directory, then invokes a fresh Docker container.
4. **Container limits:** the candidate container has no network, read-only root and workspace, dropped capabilities, no-new-privileges, and configured CPU, memory, process, and wall-clock limits.
5. **Host/container separation:** OpenEvolve and LLM-provider communication remain on the host. Candidate code and the evaluation module run only in the container; no host API keys are passed into it.
6. **Retained evidence:** the selected candidate is written under a unique run-output directory with metrics and a SHA-256 hash. The initial program is not overwritten.
7. **Verification:** CI installs the pinned fork, tests the adapter without model calls, builds the evaluator image, and runs an actual candidate/evaluator pair inside Docker.

## Implemented in OpenEvolve AgentOS integration v1

1. **Fixed host configuration:** the Agno Toolkit receives workspace paths, evaluator, model config, iteration count, target, output folder, and Docker settings from the host application; the model cannot alter them.
2. **Restricted tool surface:** the agent can start a configured run with a run ID and inspect an existing persisted summary. It cannot change source paths, budgets, Git state, or deployment.
3. **Durable result summaries:** PostgresOpenEvolveRunStore stores best score, metrics, candidate path/hash, and output directory in a separate schema-versioned table with a SHA-256 digest.
4. **Audit lifecycle:** a started event must persist before OpenEvolve begins; a terminal event records success/failure and non-sensitive summary metadata.
5. **Duplicate prevention:** an existing run ID is rejected before a new engine invocation; the database primary key also prevents duplicate stored summaries.
6. **Verification:** unit tests verify fixed arguments, audit ordering, duplicate protection, persistence failures, and AgentOS tool registration. PostgreSQL CI tests actual summary round-trips, duplicate rejection, and integrity digest detection.

The toolkit does not create schedules or workers. It provides bounded, manually or externally triggered execution through AgentOS, with persistent result and audit records.

## Implemented in durable worker v1

1. **Typed job contract:** jobs have validated identifiers, JSON-only payload/result documents, status, attempt limits, timestamps, and lease ownership.
2. **Idempotent intake:** PostgresJobStore enforces a unique idempotency key and rejects reuse for a different job type, payload, or retry limit.
3. **Atomic claiming:** PostgreSQL transactions use row locks with SKIP LOCKED so concurrent workers do not claim the same available row.
4. **Lease and recovery:** workers renew leases during long tasks; expired jobs can be reclaimed, while exhausted expired jobs become terminal failures.
5. **Bounded retries:** a host-configured attempt limit and retry delay prevent infinite loops. Only exception type names are stored, not raw error messages.
6. **Allowlisted execution:** a worker dispatches only to host-registered Python handlers. The AgentOS Toolkit exposes only allowlisted submit_job and show_job operations.
7. **Verification:** unit tests cover success, retries, invalid results, handler allowlists, and graceful stop; PostgreSQL integration tests cover idempotency, exclusive claims, ownership, retry exhaustion, and lease recovery.

Delivery is at-least-once rather than exactly-once. A handler can perform an external side effect and then lose its process before the completion transaction. External operations must use stable idempotency keys. Job payloads must not contain secrets, and arbitrary code or shell commands are never dispatched from payload data.

## Evolution job handlers

The create_arsi_run_handler and create_openevolve_run_handler factories bind the existing engines to the durable Worker. They accept only ID-only payloads and validate stable idempotency keys; all recipe/config paths, time budgets, iteration counts, evaluator settings, output directories, and sandbox settings are fixed by host code.

These handlers deliberately require one attempt per job. ARSI is never automatically resumed by a worker retry. OpenEvolve returns an already-persisted summary when available and refuses to rerun into an existing output directory if the summary is missing. This makes crash recovery inspectable rather than destructive. create_job_toolkit supports max_attempts_by_type so other idempotent handlers can retain bounded retries.

The ARSI handler treats the engine's own non-success terminal status as a failed job. The OpenEvolve handler persists the completed summary before returning it to the queue. Both emit append-only audit start/finish events and store exception type names rather than raw exception messages.


## Customer product factory v1

- ProductSpec accepts a strict, secret-free allowlist of customer metadata.
- A host-side registry selects the versioned Telegram AI support template. No customer field becomes a filesystem path or shell command.
- Each order is built in a separate staging directory and packaged as a standalone ZIP with source, test suite, configuration example, Docker/Compose files and install docs.
- DockerProductValidator runs project tests with no network, a read-only workspace/root, dropped capabilities and resource limits.
- A manifest records per-file SHA-256 hashes and validation evidence; a sidecar report records the ZIP checksum and request fingerprint.
- Repeating the same request reuses the checked release. Conflicting metadata, bad reports, corrupted output, incomplete directories or symlinks fail closed.
- The customer.generate worker handler accepts metadata only; validator, template and output location are host-configured.
- CI verifies hidden package resources in the wheel and performs a Docker image smoke test using only fake values and no network.

The first product is a reusable Telegram support baseline, not a fully customized business integration. Arbitrary prompt-to-code generation, Instagram, customer-specific integrations and automatic customer deployment are not implemented yet. Customers supply and pay for their own Telegram/model credentials, servers and API usage.


## Registered customer product templates

OPMF selects project scaffolds through a host-owned ProductTemplate registry. The customer job payload can name a registered product type but cannot supply a package path, filename, shell command, model endpoint, credential, or output directory.

The registry currently contains:

1. telegram.ai_support: Telegram long polling, SQLite conversation state, customer-owned OpenAI-compatible model endpoint, and a non-root Docker image.
2. instagram.dm_support: Meta Instagram Login Send API, signed Webhook endpoint, idempotent SQLite inbox, bounded conversation history, disclosure of automated replies, and a non-root Docker image.

Each generated project is tested using the Docker sandbox with no network, read-only workspace/root, dropped capabilities, no-new-privileges, and resource limits. Product manifests contain request fingerprints and per-file SHA-256 digests; release reports contain the ZIP checksum. Repeated identical requests reuse the verified release. Corrupt, incomplete, or conflicting output fails closed.

The Instagram template follows Meta's Instagram API with Instagram Login. It requires an Instagram Professional account, an Instagram User access token with the messaging permissions, App Secret and webhook verification token. Meta App Review/Advanced Access and app publication are needed for broader customer access/live webhooks. The template deliberately sends replies only after a user message and enforces a conservative 24-hour window; it does not scrape, send cold DMs, or automate promotions. The customer owns API keys and server deployment.

## Safety boundaries

- Candidate values in the OPMF numeric optimizer are data, not executable programs.
- The numeric engine never executes candidate-supplied Python, shell commands, or generated source code.
- OpenEvolve model calls run on the host process; configure credentials only in the host environment or OpenEvolve config.
- The OpenEvolve candidate container receives no environment secrets and has network disabled. Its workspace mount is read-only.
- The evaluation bundle is trusted application code and shares a container with the candidate; it must run candidates as separate subprocesses, never import them into the evaluator process, and independently compute scores rather than trust candidate-reported metrics.
- Evaluators are trusted Python components. Do not pass untrusted evaluator code into the process.
- Docker is defense-in-depth, not a perfect security boundary. Hostile workloads require a dedicated patched host or VM; stronger multi-tenant isolation should use microVMs or disposable VMs.
- The sandbox must not receive the Docker socket or secrets.
- The ARSI bridge never invokes a shell and does not permit Recipe/plugin paths outside its workspace.
- The ARSI CLI inherits the caller's environment unless explicitly overridden; provide only the credentials required for the selected Recipe.
- The Recipe must set explicit ARSI operation/evaluation/time budgets. The bridge's process timeout is a separate outer limit.
- Audit start-event persistence is required before ARSI is invoked when an audit store is configured. A missing completion event means the result is uncertain, not that the operation failed.
- SHA-256 digests detect payload corruption but are not tamper-proof against an actor who can rewrite both data and digest columns.
- The Agno Toolkit does not expose filesystem editing, Git writes, deployment, merge, or credential-management tools.
- Production changes require regression evaluation, human approval, and a rollback path.
- AgentOS durable jobs and scheduler capabilities must be enabled deliberately, with persistent storage and explicit retry/idempotency policies.

## Current limitations

- The initial mutation operator supports bounded numeric parameters only.
- The first selector uses tournament parent choice and elitist survival; crossover and adaptive strategies are not included.
- JSONL history is append-only and intended for a single writer. Multi-process coordination and tamper-evident storage are future work.
- The Docker sandbox adapter is not yet integrated with the evaluator protocol.
- The Agno runtime adapter provides runtime construction plus ARSI, OpenEvolve, and durable-job toolkits; a generic supervised worker now exists, but no production task handlers are registered by default.
- ARSI is invoked as a subprocess; there is no long-running worker or automatic Recipe generation yet.
- Scheduler and Agno durable queue support can be enabled, but no recurring ARSI job is registered automatically. The OPMF job worker is a separate, explicitly launched process.
- ARSI's candidate-editing environment and evaluator must be configured by the Recipe. The OPMF Docker sandbox is not automatically imposed on ARSI's subprocesses.
- OpenEvolve v1 supports Python source and numeric evaluation metrics. Project-specific dependencies must be included in a derived evaluator image.
- OpenEvolve is exposed through a separate host-configured AgentOS Toolkit and its summaries are written to PostgresOpenEvolveRunStore; it does not reuse the numeric RunResult schema.
- EvoAgentX, DSPy, and EvoSkill are not yet integrated.
- The current tests establish core behavior, the ARSI credential-free integration path, AgentOS toolkit registration, and PostgreSQL persistence; they do not prove improvement for every objective function or complete resistance to container escapes.

## Next engineering stages

1. Add explicit approval and scheduling controls for self-evolution requests, with independent baseline comparison and candidate review.
2. Build the customer product factory: requirement intake, code generation, isolated tests, packaging, and release evidence.
3. Add release packaging, product isolation, and end-to-end recovery tests.
4. Integrate EvoAgentX, DSPy, and EvoSkill behind separate adapters where tests show a clear benefit.

## License and reference-code policy

Reference repositories are for technical research. Forking does not grant permission to copy code. Check each repository's actual license, file-level notices, dependencies, and attribution requirements before any reuse. Prefer independent implementations when compatibility is unclear.
