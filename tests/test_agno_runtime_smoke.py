from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("agno")

from agno.db.sqlite import SqliteDb

from opmf.integrations.agno_runtime import create_agent_os


def test_agent_os_builds_a_fastapi_app_without_external_model_calls(
    tmp_path: Path,
) -> None:
    database = SqliteDb(db_file=str(tmp_path / "agentos.db"))
    runtime = create_agent_os(
        agents=[],
        db=database,
        scheduler=False,
        mcp=False,
        tracing=False,
    )

    app = runtime.get_app()

    assert app is not None
    assert callable(app)
