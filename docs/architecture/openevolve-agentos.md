# OpenEvolve AgentOS Toolkit v1

## Scope

This layer exposes the existing OpenEvolveClient to an Agno AgentOS-hosted agent and persists completed run summaries in PostgreSQL.

OpenEvolve remains a separate code-evolution engine. It does not reuse OPMF's numeric-parameter RunResult because candidate source code, evaluator metrics, and numeric parameter histories have different schemas.

## Install

~~~bash
python -m pip install -e ".[runtime,postgres,openevolve]"
~~~

Build the pinned evaluator image as described in [OpenEvolve adapter v1](openevolve.md).

## Host-side configuration

The application constructs:
- an OpenEvolveClient with a fixed workspace and Docker image/resource settings
- a PostgresOpenEvolveRunStore sharing the AgentOS PostgreSQL engine
- a PostgresAuditStore sharing the same engine
- an Agno Toolkit with fixed initial program, evaluation bundle, evaluator, OpenEvolve config, iteration count, target score, output directory, and file-size limits

The model cannot choose or change any of those settings.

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

# The application supplies a configured Agno Model instance.
agent = Agent(
    name="OPMF code evolution controller",
    model=configured_model,
    tools=[toolkit],
    db=database,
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

## Tool contract

The Toolkit exposes exactly two tools:

- run_code_evolution(run_id): run one configured OpenEvolve experiment. The only model-controlled input is the run ID.
- show_code_evolution(run_id): read a stored summary. It never invokes OpenEvolve.

The factory validates the fixed iteration count and caps it at 1,000. Run IDs are limited to 128 ASCII letters, digits, dots, underscores, and hyphens.

Before execution, OPMF checks whether the run ID already exists. If it does, execution is rejected and the stored result should be inspected. The PostgreSQL primary key is a second duplicate guard. Do not retry a run with an uncertain result; first inspect the output directory and persisted summary.

## Persistence contract

PostgresOpenEvolveRunStore stores:
- schema version and run ID
- best score and JSON-safe metrics
- best candidate path and SHA-256
- output directory
- canonical SHA-256 digest of the complete summary

The best candidate source file is retained in the workspace output directory; its content is not duplicated into PostgreSQL.

PostgresAuditStore records a started event before the OpenEvolve client is called. If the start event cannot be written, the run does not begin. After the engine returns, the summary is stored before the terminal succeeded audit event is written. If summary persistence fails, a failed audit event is attempted and the error is surfaced. If the terminal audit write fails after the summary is stored, the run remains retrievable with show_code_evolution.

SHA-256 detects accidental payload changes. It is not tamper-proof against database actors who can rewrite both data and digest.

## Deliberate limits

- No arbitrary paths, config, model provider, target, iteration budget, or Docker settings are accepted from the model.
- No filesystem editing or initial-program overwrite.
- No Git branch, commit, pull request, merge, or deployment tools.
- No recurring schedule or autonomous worker is created by this Toolkit.
- No candidate is promoted to production based only on score.
- The evaluation bundle must still execute the candidate as a separate subprocess and compute its own metrics.
- A live LLM improvement run is not part of the credential-free CI suite. CI validates adapter behavior and the real Docker candidate/evaluator execution path without a model-provider call.

## Verification

The default CI matrix verifies toolkit argument bounds, persistence ordering, audit behavior, and construction inside AgentOS without a model call. The PostgreSQL 16 integration suite checks run summary storage, duplicate run rejection, and digest mismatch detection against a real database.
