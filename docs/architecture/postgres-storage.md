# PostgreSQL Persistence v1

## Scope

OPMF can use PostgreSQL for three separate persistence concerns:

1. Agno AgentOS sessions, runs, memories, schedules, queue state, and other AgentOS records through Agno's `PostgresDb`.
2. OPMF evolution run history through `PostgresHistoryStore`.
3. ARSI/AgentOS operation audit events through `PostgresAuditStore`.

Install the optional dependencies:

~~~bash
python -m pip install -e ".[runtime,postgres]"
~~~

The PostgreSQL driver is psycopg 3. The expected URL form is:

~~~text
postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE
~~~

## Share one engine

~~~python
import os

from agno.db.postgres import PostgresDb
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
~~~

The stores accept either a PostgreSQL URL or an existing SQLAlchemy PostgreSQL engine. Passing `database.db_engine` reuses Agno's connection pool. Each store creates its own table if it does not exist. Schema and table identifiers are validated before use.

## Evolution history

~~~python
from opmf.memory.postgres import PostgresHistoryStore

history = PostgresHistoryStore(
    engine=database.db_engine,
    schema=database.db_schema,
)
history.save(run_result)
loaded = history.get(run_result.run_id)
all_runs = history.load_all(limit=100)
~~~

A run ID is the primary key. Re-saving the same ID is rejected rather than overwritten. Each row stores a versioned JSON document and a canonical SHA-256 digest. Reads verify the digest and basic schema invariants before returning a document.

## ARSI audit events

~~~python
from opmf.integrations.agno_arsi import create_arsi_toolkit

toolkit = create_arsi_toolkit(
    client,
    audit_store=audit,
    actor_id="opmf-evolution-agent",
)
~~~

For each `doctor`, `run`, or `show` operation, the toolkit writes a `started` event before calling the ARSI bridge, then writes a terminal event with duration and outcome.

- If the start event cannot be persisted, ARSI is not invoked.
- If the terminal event cannot be persisted, the start event remains. Treat the outcome as uncertain and inspect the ARSI record before considering a retry.
- Audit metadata must contain only non-sensitive identifiers/status fields. Raw stdout/stderr, API keys, and environment values are not stored.
- The application exposes insert and list operations, not update/delete methods. Configure PostgreSQL roles and grants to enforce the desired append-only policy at the database layer.

SHA-256 detects accidental payload corruption. It is not a tamper-proof chain: an administrator or attacker with permission to rewrite both payload and digest can replace a row without detection. Use restricted database roles, backups, and external immutable log retention for stronger guarantees.

## Durable AgentOS execution

~~~python
from opmf.integrations.agno_runtime import create_agent_os

runtime = create_agent_os(
    agents=[agent],
    db=database,
    scheduler=True,
    durable_queue=True,
    max_concurrency=2,
)
app = runtime.get_app()
~~~

This enables Agno's scheduler and durable queue using the configured PostgreSQL-backed AgentOS database. It does not create a recurring ARSI schedule or automatically start a self-improvement loop. A schedule must be defined separately with an explicit Recipe, resource budgets, retry/idempotency policy, and monitoring.

## Verification

CI starts PostgreSQL 16 and verifies:

- RunResult persistence and retrieval
- duplicate run ID rejection
- payload digest mismatch detection
- audit event append and filtered listing
- Agno PostgresDb AgentOS app construction with scheduler and durable queue enabled

The tests use synthetic, credential-free data and do not call an LLM or deploy code.
