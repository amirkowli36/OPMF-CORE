# ARSI Bridge v1

## Scope

OPMF invokes the independently installed ARSI CLI as a child process. ARSI remains a separate Node.js application with its own runtime, plugin registry, Recipe format, and `.rsi/` state directory.

This integration deliberately avoids copying ARSI internals into the Python package or installing ARSI as a Python dependency.

## Requirements

- Node.js 24.x
- pnpm 11.22.0
- An ARSI source checkout installed with `pnpm install --frozen-lockfile` and built with `pnpm build`, or an equivalent installed ARSI CLI
- A pre-existing ARSI workspace containing a valid Recipe and any referenced baseline, target, and plugin directories

See the [ARSI getting-started guide](https://github.com/amirkowli36/arsi/blob/master/docs/users/getting-started.md) and [CLI reference](https://github.com/amirkowli36/arsi/blob/master/skills/arsi/references/cli.md).

## Python API

~~~python
from opmf.integrations.arsi_bridge import ArsiClient

client = ArsiClient(
    command=("arsi",),
    workspace="./my-arsi-workspace",
    recipe_path="recipe.yaml",
    plugin_dirs=("plugins",),
    timeout_seconds=900,
)

doctor = client.doctor()
run = client.run("experiment-001", timeout_seconds=900)
record = client.show("experiment-001")
~~~

For a source checkout, use an argv prefix such as `("node", "/absolute/path/to/arsi/dist/src/entries/cli/main.js")`.

## Safety and execution contract

- `workspace` must exist. Recipe and plugin paths must be relative to it, exist, and resolve within it.
- Commands are passed as an argument array with `shell=False`; no shell interpolation is performed.
- Each invocation has a finite wall-clock timeout (default 300 seconds, maximum 24 hours).
- Combined stdout and stderr are checked against a configurable size limit (default 2 MB, maximum 20 MB).
- Successful commands must return a JSON object. A nonzero exit, timeout, missing executable, invalid JSON, and oversized output raise distinct bridge errors.
- Environment variables are inherited by default. Explicit overrides can add or remove variables; avoid passing unrelated credentials to the ARSI process.
- The experiment Recipe is responsible for ARSI's `evaluationRuns`, `operations`, and `elapsedWallMs` budgets. The process timeout is an independent outer bound.
- `run` requires a caller-supplied stable experiment ID. `resume=True` is explicit and must only be used after inspecting the previous record and external side effects.
- `show` is read-only and does not replay an experiment.

## Current limits

This bridge does not install ARSI, generate Recipes, create a long-running worker, schedule recurring experiments, configure model credentials, or automatically sandbox ARSI's evaluator/agent plugins. ARSI's own Recipe, plugin, and execution environment must be reviewed before a real model or code-editing experiment. The OPMF Docker sandbox is not automatically applied to ARSI.

The CI integration test runs ARSI's supplied deterministic, credential-free minimal example. It proves CLI connectivity, Recipe validation, experiment execution, and record retrieval through the OPMF bridge. It does not prove LLM-driven improvement or production readiness.
