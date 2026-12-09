# OPMF-Core

**Open-source Progressive Machine Framework**

OPMF is an independent, modular framework for controlled experimentation with systems that improve through candidate generation, evaluation, selection, and recorded evidence.

## Current status

**Milestone 3: Agno AgentOS adapter v1.** The repository contains a bounded numeric evolution engine, a Docker-backed command sandbox, and an optional Agno runtime adapter. The Agno adapter has passed real AgentOS app-construction smoke tests on Python 3.11 and 3.12.

This is not yet a complete autonomous coding agent. ARSI is not connected yet, no model provider is configured by default, and autonomous code changes are not enabled.

## Safety-first design

- Candidates in the evolution engine are numeric data, not executable source code.
- Candidate-supplied code is never executed by the evolution engine.
- The Docker sandbox never falls back to host execution.
- The sandbox is defense-in-depth, not a guarantee against container escapes.
- Untrusted evaluation workloads must not be run on a developer's personal machine or a shared production host.
- Every evolution run has configurable bounds and an evaluation budget.
- Failed evaluations are recorded and excluded from selection.
- Production changes require tests, review, explicit human approval, and rollback.
- Agno durable execution is opt-in and must be configured with a suitable persistent database.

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

The adapter does not configure a model, start autonomous jobs, or enable durable queue execution implicitly. Those are deployment decisions and will be introduced in later, separately tested stages. See [Agno runtime notes](docs/architecture/agno-runtime.md).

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
- src/opmf/integrations: optional external runtime adapters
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
