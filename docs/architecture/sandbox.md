# OPMF Sandbox v1

## Scope

The first sandbox adapter runs an explicitly supplied argument vector inside Docker. It does not evaluate Python callables in the OPMF process, and it never falls back to host execution when Docker is unavailable.

## Default controls

- No network: --network=none.
- Read-only container root filesystem.
- Candidate workspace mounted read-only at /workspace.
- All Linux capabilities dropped.
- no-new-privileges enabled.
- CPU, memory, process-count, open-file, file-size, and wall-clock limits.
- A small /tmp tmpfs mounted with noexec, nosuid, and nodev.
- Image pull disabled during execution; the image must already exist locally.
- Commands are passed as an argv list, never through a host shell.

## Important limitations

Docker is an additional isolation layer, not a mathematical guarantee against container escapes or kernel vulnerabilities. Do not expose the Docker socket to candidate code. Run hostile workloads only on a dedicated, patched host or VM with a hardened container runtime. For stronger multi-tenant isolation, use a microVM or a dedicated disposable VM.

The default image tag is a convenience for development. Production deployments should configure an image pinned by digest, scan it, and control its update process.

The runner truncates output returned to the caller, but subprocess pipe capture can still temporarily consume memory before truncation. Treat this first version as a development boundary, not a complete hostile-output defense. A streaming bounded-output collector is required before accepting arbitrary public workloads.

The runner is intentionally not wired into the evolution engine yet. Integration requires an explicit evaluation adapter, a defined input/output contract, and end-to-end security tests. Existing trusted evaluators remain unchanged.

## Usage

~~~python
from opmf.sandbox import DockerSandboxRunner

result = DockerSandboxRunner().run(
    ["python", "-I", "candidate.py"],
    workspace="./candidate-workspace",
)

if result.timed_out:
    print("Candidate exceeded its time budget")
elif result.return_code != 0:
    print(result.stderr)
else:
    print(result.stdout)
~~~

The workspace must exist and contain only candidate files; filesystem roots are rejected. Never place secrets, credentials, SSH keys, cloud configuration, or unrelated personal files in the workspace. The container sees the mounted directory read-only.
