# OpenEvolve Adapter v1

## Scope

OPMF integrates the pinned amirkowli36 OpenEvolve fork as a Python-code evolution engine. This is separate from OPMF's numeric-parameter EvolutionEngine.

The host-side OpenEvolve process reads its configuration, calls the configured model provider, generates candidate source files, and writes checkpoints. Candidate source and the evaluation module are copied to a fresh temporary directory for each evaluation and executed inside a Docker container.

## Install

~~~bash
python -m pip install -e ".[openevolve]"
docker build -f docker/openevolve-evaluator.Dockerfile -t opmf-openevolve-evaluator:0.1.0 .
~~~

The Docker image includes the pinned OpenEvolve package and common runtime dependencies. For project-specific evaluator dependencies, create a derived image based on opmf-openevolve-evaluator:0.1.0 and install the extra packages at build time.

The Docker image must already exist locally. The OPMF runner uses --pull=never.

## Workspace layout

~~~text
workspace/
  initial.py
  configs/
    openevolve.yaml
  evaluation/
    evaluator.py
    fixtures/
      ...
  openevolve-runs/
~~~

The evaluator bundle is trusted code. Its evaluate(program_path) function must launch the candidate as a separate subprocess (for example with subprocess.run, a finite timeout, captured output, and a minimal environment), parse its output, and calculate the metrics itself. **Never import or execute candidate code in the evaluator's own Python process.** An imported candidate can inspect or alter the evaluator's in-process state and forge the evaluation result. The function must return a non-empty metrics mapping with at least one finite numeric metric.

The bundle is copied for each evaluation. Symlinks and environment files are excluded; Git metadata, virtual environments, node_modules, and Python cache directories are excluded too. Bundle size, file count, and candidate size have bounded defaults that can be adjusted by the host application.

## Run

~~~python
from opmf.integrations.openevolve import OpenEvolveClient
from opmf.sandbox import SandboxConfig

client = OpenEvolveClient(
    workspace="./workspace",
    sandbox_config=SandboxConfig(
        image="opmf-openevolve-evaluator:0.1.0",
        timeout_seconds=120,
        memory_limit="1g",
        cpu_limit=2.0,
    ),
)

result = client.run(
    initial_program="initial.py",
    evaluation_bundle="evaluation",
    evaluator_file="evaluator.py",
    config_file="configs/openevolve.yaml",
    iterations=30,
    run_id="first-benchmark",
)

print(result.best_score)
print(result.metrics)
print(result.best_code_path)
print(result.best_code_sha256)
~~~

The OpenEvolve YAML config must define at least one model. Model-provider credentials remain in the host environment/configuration and are not passed into the evaluator container. The configured Docker timeout is enforced per candidate; OPMF raises OpenEvolve's host-side evaluator timeout to a slightly larger value so the Docker process can terminate cleanly first.

## Isolation model

The candidate/evaluation container uses OPMF's Docker sandbox runner. The trusted evaluator and untrusted candidate share the container, but the evaluator must execute the candidate in a separate child process and calculate the score independently. The candidate must not be imported into the evaluator process.

- network disabled
- read-only root filesystem and read-only workspace mount
- all Linux capabilities dropped
- no-new-privileges
- CPU, memory, PID, open-file, file-size, and wall-clock limits
- no Docker socket and no inherited host environment secrets

The temporary directory is removed after each evaluation. OpenEvolve's run output and checkpoints remain in a unique directory under openevolve-runs/run_id. The selected candidate is saved as best_candidate.py with its SHA-256 hash. The initial program is never overwritten.

Docker is a defense-in-depth boundary, not a perfect security guarantee. Run hostile candidate workloads on a dedicated, patched VM/host and do not co-locate secrets or production services with the evaluator daemon.

## Current limitations

- Python source files only.
- A trusted evaluation bundle is required and runs in the same container as the candidate.
- Project-specific Python packages must be baked into a derived image before the run.
- Model-provider traffic comes from the host-side OpenEvolve process.
- The adapter does not configure model providers, create an autonomous schedule, expose Git write/merge/deployment actions, or promote candidates to production.
- Run results are not yet normalized into the numeric RunResult schema or written to PostgresHistoryStore; code evolution and numeric parameter evolution retain separate result types.

## Verification

CI installs the pinned OpenEvolve fork and runs adapter tests with no model API call. It also builds the evaluator image and executes a small candidate/evaluator pair inside a real Docker container. The test verifies process isolation and metric transfer, not LLM-driven improvement quality.
