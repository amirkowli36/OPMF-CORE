# Agno Runtime and ARSI Toolkit

## Scope

OPMF exposes an optional adapter around Agno AgentOS. It does not make Agno a mandatory dependency of the numeric evolution core.

Install the runtime extra:

~~~bash
python -m pip install -e ".[runtime]"
~~~

Create an AgentOS app:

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

## Register ARSI as agent tools

ARSI remains a separate Node.js application. Configure the bridge with a pre-existing Recipe workspace, then wrap it in the Agno Toolkit:

~~~python
from agno.agent import Agent
from agno.db.sqlite import SqliteDb
from opmf.integrations.arsi_bridge import ArsiClient
from opmf.integrations.agno_arsi import create_arsi_toolkit
from opmf.integrations.agno_runtime import create_agent_os_app

client = ArsiClient(
    command=("arsi",),
    workspace="./my-arsi-workspace",
    recipe_path="recipe.yaml",
    plugin_dirs=("plugins",),
    timeout_seconds=900,
)
toolkit = create_arsi_toolkit(client, max_run_seconds=900)

database = SqliteDb(db_file="data/agentos.db")
agent = Agent(
    name="OPMF evolution controller",
    tools=[toolkit],
    db=database,
    instructions="Inspect readiness before starting a bounded experiment.",
)

app = create_agent_os_app(
    agents=[agent],
    db=database,
    scheduler=False,
    mcp=False,
    tracing=False,
)
~~~

Supply a model explicitly when constructing the Agent for interactive tool selection. OPMF does not select a model provider or read model credentials automatically.

## Tool contract

The toolkit exposes exactly three operations:

- `doctor_recipe()`: run ARSI doctor in JSON mode and return its readiness report.
- `run_experiment(experiment_id)`: start one new experiment using the configured Recipe and a fixed host-configured timeout.
- `show_experiment(experiment_id)`: read an existing record without replaying it.

The model cannot choose the workspace, Recipe, plugin directories, executable, or maximum run timeout. Those are host-side configuration. The Recipe itself must define ARSI evaluation, operation, and elapsed-time budgets.

The toolkit instructions require the agent to check readiness before a run, start experiments only when explicitly requested or triggered by an approved schedule, inspect the result afterward, avoid automatic retry/resume of uncertain runs, and avoid unsupported improvement claims.

## Configuration rules

- A database must be supplied explicitly to AgentOS.
- Scheduler, MCP, tracing, and authorization are explicit caller choices.
- Durable queue execution is disabled by default.
- When enabled, durable queue execution uses Agno's QueueConfig and a caller-supplied concurrency limit.
- The adapter does not select an LLM provider or read API keys.
- The toolkit does not expose file editing, Git writes, deployment, merge, or credential-management operations.
- The adapter does not automatically start the server or schedule evolution runs.

## Verification

CI installs the pinned Agno runtime extra, runs unit tests, constructs an AgentOS FastAPI application with a temporary SQLite database, and verifies that the ARSI toolkit registers its three operations. A separate CI job builds ARSI and runs its deterministic credential-free minimal experiment through the Python bridge on Python 3.12.

## Not included yet

A long-running ARSI worker, automatic scheduler, provider configuration, PostgreSQL deployment, OPMF orchestrator/evaluator agents, candidate deployment, and production self-modification remain separate engineering stages. Do not treat this toolkit as an unrestricted self-modifying system.
