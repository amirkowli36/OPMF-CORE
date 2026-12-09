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

The engine supports minimization or maximization and is deterministic for the same configuration, initial candidate, and evaluator behavior.

## Safety boundaries

- Candidate values are data, not executable programs.
- The engine never executes candidate-supplied Python, shell commands, or generated source code.
- Evaluators are trusted Python components. Do not pass untrusted evaluator code into the process.
- Untrusted evaluation workloads require a separately designed sandbox boundary before they are connected.
- The engine never modifies source files, commits changes, or deploys candidates.
- Production changes require regression evaluation, human approval, and a rollback path.

## Current limitations

- The initial mutation operator supports bounded numeric parameters only.
- The first selector uses tournament parent choice and elitist survival; crossover and adaptive strategies are not included.
- JSONL history is append-only and intended for a single writer. Multi-process coordination and tamper-evident storage are future work.
- The sandbox, agent, and external integration packages are extension points, not implemented services.
- The current tests establish core behavior; they do not prove improvement for every possible objective function.

## Next engineering stages

1. Expand deterministic tests and benchmark the optimizer on known objective functions.
2. Add a sandbox contract for untrusted workloads, with strict resource and filesystem boundaries.
3. Add pluggable candidate representations for prompts and agent configurations.
4. Add higher-level agent and model integrations only after the core and sandbox interfaces are validated.

## License and reference-code policy

Reference repositories are for technical research. Forking does not grant permission to copy code. Check each repository's actual license, file-level notices, dependencies, and attribution requirements before any reuse. Prefer independent implementations when compatibility is unclear.
