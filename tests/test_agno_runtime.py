from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

import pytest

from opmf.integrations.agno_runtime import create_agent_os


def install_fake_agno(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []

    class FakeAgentOS:
        def __init__(self, **kwargs: object) -> None:
            calls.append(kwargs)

    class FakeQueueConfig:
        def __init__(self, **kwargs: object) -> None:
            self.options = kwargs

    agno_module = ModuleType("agno")
    os_module = ModuleType("agno.os")
    os_module.AgentOS = FakeAgentOS  # type: ignore[attr-defined]
    os_module.QueueConfig = FakeQueueConfig  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agno", agno_module)
    monkeypatch.setitem(sys.modules, "agno.os", os_module)
    return calls


def test_create_agent_os_passes_explicit_runtime_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = install_fake_agno(monkeypatch)
    agents = [object()]
    database = object()

    runtime = create_agent_os(
        agents=agents,
        db=database,
        scheduler=True,
        mcp=True,
        tracing=False,
        authorization=True,
    )

    assert isinstance(runtime, object)
    assert calls == [
        {
            "agents": agents,
            "db": database,
            "scheduler": True,
            "mcp": True,
            "tracing": False,
            "authorization": True,
        }
    ]


def test_durable_queue_is_opt_in_and_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = install_fake_agno(monkeypatch)

    create_agent_os(agents=[], db=object())
    create_agent_os(
        agents=[],
        db=object(),
        durable_queue=True,
        max_concurrency=3,
    )

    assert "queue" not in calls[0]
    queue = calls[1]["queue"]
    assert isinstance(queue, SimpleNamespace) or hasattr(queue, "options")
    assert queue.options == {"durable": True, "max_concurrency": 3}  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("kwargs", "error", "message"),
    [
        ({"agents": "not-a-sequence", "db": object()}, TypeError, "agents"),
        ({"agents": [], "db": None}, ValueError, "db"),
        ({"agents": [], "db": object(), "durable_queue": "yes"}, TypeError, "durable_queue"),
        ({"agents": [], "db": object(), "max_concurrency": 0}, ValueError, "max_concurrency"),
    ],
)
def test_create_agent_os_rejects_invalid_configuration(
    monkeypatch: pytest.MonkeyPatch,
    kwargs: dict[str, object],
    error: type[Exception],
    message: str,
) -> None:
    install_fake_agno(monkeypatch)
    with pytest.raises(error, match=message):
        create_agent_os(**kwargs)  # type: ignore[arg-type]
