# OPMF-Core

**Open-source Progressive Machine Framework**

OPMF is an independent, modular framework for controlled experimentation with systems that improve through candidate generation, evaluation, selection, and recorded evidence.

## Current status

**Milestone 4: ARSI bridge v1.** OPMF now includes an optional Agno AgentOS runtime adapter and a bounded subprocess bridge to an independently installed ARSI CLI. The bridge has a fixed workspace, validated relative paths, no-shell process execution, explicit timeouts, output-size limits, JSON protocol checks, and separate doctor/run/show operations.

The ARSI integration is verified against the public `amirkowli36/arsi` source checkout by running its credential-free minimal experiment through the OPMF bridge in CI. This proves the integration path and ARSI's deterministic demo workflow, not real-model quality improvement or autonomous production self-modification.

## Safety-first design

- Candidate values in the OPMF numeric optimizer are data, not executable source code.
- Candidate-supplied code is never executed by the numeric evolution engine.
- The Docker sandbox never falls back to host execution.
- The sandbox is defense-in-depth, not a guarantee against container escapes.
- Untrusted evaluation workloads must not be run on a developer's personal machine or a shared production host.
- ARSI runs as a separate Node.js process in a caller-selected workspace.
- ARSI Recipes must define their own operation, evaluation, and elapsed-time budgets; OPMF adds a separate process timeout.
- The bridge never invokes a shell and confines Recipe and plugin paths to the configured ARSI workspace.
- No autonomous scheduler, model provider, or self-modifying deployment is enabled implicitly.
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

See [Agno runtime notes](docs/architecture/agno-runtime.md).

## ARSI bridge

ARSI is a separate Node.js application, not a Python library dependency. Install and build the ARSI checkout with Node.js 24.x and pnpm 11.22.0 as described in the [ARSI setup guide](https://github.com/amirkowli36/arsi/blob/master/docs/users/getting-started.md). Then point OPMF at its CLI and an existing Recipe workspace:

~~~python
from opmf.integrations.arsi_bridge import ArsiClient

client = ArsiClient(
    command=("arsi",),
    workspace="./my-arsi-workspace",
    recipe_path="recipe.yaml",
    plugin_dirs=("plugins",),
    timeout_seconds=900,
)

readiness = client.doctor()
print(readiness.payload)

run = client.run("opmf-experiment-001", timeout_seconds=900)
print(run.status)

record = client.show("opmf-experiment-001")
print(record.payload)
~~~

The Recipe and plugin directory must already exist inside the workspace. The Recipe owns ARSI's evaluation/operation budgets; `timeout_seconds` is an additional wall-clock limit around each CLI call. The bridge does not install ARSI, configure model credentials, create a Recipe, schedule recurring runs, or apply candidates to production. See [ARSI bridge design and limits](docs/architecture/arsi-bridge.md).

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
- src/opmf/memory: append-only JSONL experiment history
- src/opmf/sandbox: Docker-backed isolated command runner
- src/opmf/agents: reserved for agent integrations
- src/opmf/integrations: optional Agno and ARSI adapters
- tests: automated regression and integration smoke tests
- docs: architecture and development notes
- research: reference-project and license audits

## Development

Python 3.11 or newer.

~~~bash
python -m pip install -e ".[dev,runtime]"
python -m pytest -q
python -m ruff check .
~~~

See [the architecture outline](docs/architecture/overview.md) and [reference-project register](research/reference-projects.md).
