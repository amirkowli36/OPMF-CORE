# OPMF-Core

**Open-source Progressive Machine Framework**

OPMF is an independent, modular framework for controlled experimentation with systems that improve through candidate generation, evaluation, selection, and recorded evidence.

## Current status

**Milestone 1: initial numeric evolution core.** The first usable engine performs bounded numeric search with seeded Gaussian mutation, elitist selection, evaluator contracts, evaluation limits, and append-only JSONL run history.

This is a foundation, not yet an autonomous coding agent. Prompt optimization, model-driven candidate generation, sandboxed execution, and production change management remain future integrations.

## Safety-first design

- Candidates are numeric data, not executable source code.
- Candidate-supplied Python, shell commands, and generated source are never executed by the engine.
- Evaluators are trusted application components. Untrusted evaluation code must be isolated before integration.
- Every run has configurable bounds and an evaluation budget.
- Failed evaluations are recorded and excluded from selection.
- The engine returns results; it never edits or deploys production files.
- Changes to trusted components require tests, review, and explicit human approval.

## Quick start

Create a trusted evaluator for the objective you want to optimize:

```python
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
```

The example minimizes (x^2 + y^2). Replace the evaluator with a trusted objective for your own numeric task.

## Repository layout

- `src/opmf/core`: immutable candidate, evaluation, and run models
- `src/opmf/evolution`: configuration, mutation, selection, and engine
- `src/opmf/evaluation`: evaluator protocol
- `src/opmf/memory`: append-only JSONL experiment history
- `src/opmf/sandbox`: reserved for isolated evaluation execution
- `src/opmf/agents`: reserved for agent integrations
- `src/opmf/integrations`: external adapters
- `tests`: automated regression tests
- `benchmarks`: reproducible evaluation tasks
- `docs`: architecture and development notes
- `research`: reference-project and license audits

## Development

Python 3.11 or newer.

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
```

See [the architecture outline](docs/architecture/overview.md) and [reference-project register](research/reference-projects.md).
