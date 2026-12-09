# OPMF-Core

**Open-source Progressive Machine Framework**

OPMF is an independent research and engineering framework for building modular AI systems that can improve through controlled experimentation, evaluation, and selection.

## Safety-first development
- Evaluation and regression checks precede candidate acceptance.
- Experimental code must run in an isolated sandbox.
- No autonomous production-code changes or deployment.
- Changes to trusted components require explicit human approval.
- Every experiment must be traceable and reversible.

## Project status
**Milestone 0: repository scaffold and architecture definition.** No autonomous evolution engine is implemented yet.

## Repository layout
- `src/opmf/core`: framework contracts and lifecycle
- `src/opmf/evolution`: candidate generation and selection
- `src/opmf/evaluation`: metrics and regression checks
- `src/opmf/memory`: experiment history
- `src/opmf/sandbox`: isolated execution
- `src/opmf/integrations`: external adapters
- `tests`: automated tests
- `benchmarks`: reproducible evaluation tasks
- `docs`: architecture and development notes
- `research`: reference-project and license audits

## Development
Python 3.11 or newer.

Install development dependencies:

```bash
python -m pip install -e ".[dev]"
pytest
```

See [the architecture outline](docs/architecture/overview.md) and [reference-project register](research/reference-projects.md).
