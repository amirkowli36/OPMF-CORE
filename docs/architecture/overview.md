# OPMF Architecture: Initial Outline

## Purpose
OPMF is an independent, modular framework for controlled experimentation with self-improving AI systems.

## Core principles
1. **Evaluation before evolution:** no candidate is accepted without reproducible evaluation.
2. **Isolation:** experiments run in a sandbox, separate from trusted runtime code.
3. **Human approval:** changes that affect trusted code or deployment require explicit approval.
4. **Traceability:** every experiment records inputs, candidate version, metrics, and decision.
5. **Rollback:** accepted changes must remain reversible.

## Initial components
- Core: lifecycle and orchestration contracts.
- Evolution: candidate generation and selection.
- Evaluation: deterministic tests, metrics, and regression checks.
- Memory: experiment history and reusable findings.
- Sandbox: isolated execution boundary.
- Integrations: adapters to external agent/evolution systems.

## Non-goals for the first milestone
- Autonomous modification of production code.
- Unrestricted tool or network access for generated candidates.
- Copying implementation code from reference repositories before license review.

## First implementation milestone
Establish package layout, baseline tests, and explicit interfaces before implementing mutation or autonomous agent behavior.
