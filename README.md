# OPMF-Core

**Open-source Progressive Machine Framework**

OPMF is an independent, modular framework for controlled experimentation with systems that improve through candidate generation, evaluation, selection, and recorded evidence.

## Current status

**Milestone 2: initial numeric evolution core and Docker sandbox adapter.** The evolution engine performs bounded numeric search with seeded Gaussian mutation, elitist selection, evaluator contracts, evaluation limits, and append-only JSONL run history. The sandbox package adds an explicit Docker-backed command runner with no network, read-only mounts, and resource limits.

The sandbox is not yet connected to the evolution engine. This is a foundation, not yet an autonomous coding agent.

## Safety-first design

- Candidates in the evolution engine are numeric data, not executable source code.
- Candidate-supplied code is never executed by the evolution engine.
- The Docker sandbox never falls back to host execution.
- The sandbox is defense-in-depth, not a guarantee against container escapes.
- Untrusted evaluation workloads must not be run on a developer's personal machine or a shared production host.
- Every evolution run has configurable bounds and an evaluation budget.
- Failed evaluations are recorded and excluded from selection.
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
- src/opmf/integrations: external adapters
- tests: automated regression tests
- docs: architecture and development notes
- research: reference-project and license audits

## Development

Python 3.11 or newer.

~~~bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
~~~

See [the architecture outline](docs/architecture/overview.md) and [reference-project register](research/reference-projects.md).
