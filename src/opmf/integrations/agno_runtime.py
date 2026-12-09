"""Optional Agno AgentOS adapter for the OPMF runtime."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def create_agent_os(
    *,
    agents: Sequence[object],
    db: object,
    scheduler: bool = False,
    mcp: bool = False,
    tracing: bool = True,
    authorization: bool = False,
    durable_queue: bool = False,
    max_concurrency: int = 4,
) -> Any:
    """Create an Agno AgentOS instance without making Agno a core dependency.

    Durable execution is opt-in because it requires a database and deployment
    configuration suitable for Agno's durable queue. OPMF never enables it
    implicitly.
    """
    if isinstance(agents, (str, bytes)) or not isinstance(agents, Sequence):
        raise TypeError("agents must be a sequence")
    if db is None:
        raise ValueError("db must be configured explicitly")
    if not isinstance(scheduler, bool):
        raise TypeError("scheduler must be a boolean")
    if not isinstance(mcp, bool):
        raise TypeError("mcp must be a boolean")
    if not isinstance(tracing, bool):
        raise TypeError("tracing must be a boolean")
    if not isinstance(authorization, bool):
        raise TypeError("authorization must be a boolean")
    if not isinstance(durable_queue, bool):
        raise TypeError("durable_queue must be a boolean")
    if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int):
        raise TypeError("max_concurrency must be an integer")
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be at least 1")

    try:
        from agno.os import AgentOS, QueueConfig
    except ImportError as exc:
        raise RuntimeError(
            "Agno runtime dependencies are missing; install opmf-core[runtime]."
        ) from exc

    options: dict[str, object] = {
        "agents": list(agents),
        "db": db,
        "scheduler": scheduler,
        "mcp": mcp,
        "tracing": tracing,
        "authorization": authorization,
    }
    if durable_queue:
        options["queue"] = QueueConfig(
            durable=True,
            max_concurrency=max_concurrency,
        )

    return AgentOS(**options)


def create_agent_os_app(**kwargs: object) -> Any:
    """Create the FastAPI application exposed by an Agno AgentOS instance."""
    return create_agent_os(**kwargs).get_app()
