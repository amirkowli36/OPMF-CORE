# Agno Runtime Adapter v1

## Scope

OPMF exposes an optional adapter around Agno AgentOS. It does not make Agno a mandatory dependency of the numeric evolution core.

Install the runtime extra:

~~~bash
python -m pip install -e ".[runtime]"
~~~

Create an AgentOS app:

~~~python
from agno.db.sqlite import SqliteDb
from opmf.integrations.agno_runtime import create_agent_os_app

app = create_agent_os_app(
    agents=[],
    db=SqliteDb(db_file="data/agentos.db"),
    scheduler=False,
    mcp=False,
    tracing=False,
)
~~~

## Configuration rules

- A database must be supplied explicitly.
- Scheduler, MCP, tracing, and authorization are explicit caller choices.
- Durable queue execution is disabled by default.
- When enabled, durable queue execution uses Agno's QueueConfig and a caller-supplied concurrency limit.
- The adapter does not select an LLM provider or read API keys.
- The adapter does not automatically start the server or schedule evolution runs.

## Verification

CI installs the pinned Agno runtime extra, checks the AgentOS and QueueConfig imports, runs adapter unit tests, and constructs a real AgentOS FastAPI application backed by a temporary SQLite database on Python 3.11 and 3.12.

## Not included yet

ARSI process supervision, provider configuration, PostgreSQL deployment, OPMF agent registration, autonomous scheduling, approval policies, and production deployment are separate engineering stages. Do not treat this adapter as an autonomous self-modifying system.
