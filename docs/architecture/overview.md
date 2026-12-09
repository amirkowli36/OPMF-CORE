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
5. **Verification:** CI installs Agno and constructs a real AgentOS app using SQLite on Python 3.11 and 3.12, without making model calls.

This is a runtime adapter, not yet the full OPMF autonomous control plane. ARSI is not connected, no model provider is selected, PostgreSQL deployment is not configured, and no autonomous evolution schedule is enabled.

## Safety boundaries

- Candidate values in the optimizer are data, not executable programs.
- The engine never executes candidate-supplied Python, shell commands, or generated source code.
- Evaluators are trusted Python components. Do not pass untrusted evaluator code into the process.
- Docker is defense-in-depth, not a perfect security boundary. Hostile workloads require a dedicated patched host or VM; stronger multi-tenant isolation should use microVMs or disposable VMs.
- The sandbox must not receive the Docker socket or secrets.
- The engine never modifies source files, commits changes, or deploys candidates.
- Production changes require regression evaluation, human approval, and a rollback path.
- AgentOS durable jobs and scheduler capabilities must be enabled deliberately, with persistent storage and explicit retry/idempotency policies.

## Current limitations

- The initial mutation operator supports bounded numeric parameters only.
- The first selector uses tournament parent choice and elitist survival; crossover and adaptive strategies are not included.
- JSONL history is append-only and intended for a single writer. Multi-process coordination and tamper-evident storage are future work.
- The Docker sandbox adapter is not yet integrated with the evaluator protocol.
- The Agno adapter currently provides runtime construction only; it does not yet register OPMF's own agents or tools.
- ARSI integration, provider abstraction, PostgreSQL persistence, approval flows, and end-to-end autonomous evolution remain future stages.
- The current tests establish core behavior and app construction; they do not prove improvement for every objective function or complete resistance to container escapes.

## Next engineering stages

1. Connect the ARSI CLI as a separately supervised evolution service with explicit recipes, budgets, and edit boundaries.
2. Register OPMF's orchestrator, evaluator, and tool adapters with AgentOS.
3. Add PostgreSQL-backed durable state, run scheduling, and audit records.
4. Integrate OpenEvolve, EvoAgentX, DSPy, and EvoSkill behind isolated adapters.
5. Add end-to-end benchmarks, candidate comparison, approval, rollback, and recovery tests.

## License and reference-code policy

Reference repositories are for technical research. Forking does not grant permission to copy code. Check each repository's actual license, file-level notices, dependencies, and attribution requirements before any reuse. Prefer independent implementations when compatibility is unclear.
