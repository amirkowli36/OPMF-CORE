from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

POSTGRES_URL = os.environ.get("OPMF_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not POSTGRES_URL,
    reason="PostgreSQL integration service is not configured",
)


def make_run_result() -> Any:
    from opmf.core.models import (
        Candidate,
        EvaluationRecord,
        EvaluationResult,
        RunResult,
    )

    candidate = Candidate(candidate_id="candidate-1", parameters={"x": 1.25})
    evaluation = EvaluationResult(score=1.25, metrics={"loss": 1.25})
    record = EvaluationRecord(candidate=candidate, evaluation=evaluation)
    return RunResult(
        run_id="opmf-postgres-" + uuid4().hex,
        best_candidate=candidate,
        best_evaluation=evaluation,
        history=(record,),
        generations_completed=0,
        stop_reason="generation_limit_reached",
        configuration={"seed": 17},
        evaluator_name="tests.test_postgres_store.FakeEvaluator",
    )


@pytest.fixture
def postgres_engine() -> Any:
    sqlalchemy = pytest.importorskip("sqlalchemy")
    pytest.importorskip("psycopg")
    engine = sqlalchemy.create_engine(POSTGRES_URL, pool_pre_ping=True)
    schema = "opmf_test_" + uuid4().hex[:12]
    try:
        yield engine, schema
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        engine.dispose()


def test_postgres_history_roundtrip_and_digest_detection(
    postgres_engine: tuple[Any, str],
) -> None:
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    from opmf.memory.jsonl import run_result_to_dict
    from opmf.memory.postgres import PostgresHistoryStore

    engine, schema = postgres_engine
    store = PostgresHistoryStore(engine=engine, schema=schema)
    result = make_run_result()

    assert store.save(result) == result.run_id
    expected = run_result_to_dict(result)
    assert store.get(result.run_id) == expected
    assert store.load_all() == [expected]
    assert store.load_all(limit=1) == [expected]

    with pytest.raises(IntegrityError):
        store.save(result)

    with engine.begin() as connection:
        connection.execute(
            update(store.table)
            .where(store.table.c.run_id == result.run_id)
            .values(
                payload={
                    "schema_version": 1,
                    "run_id": result.run_id,
                    "history": [],
                }
            )
        )
    with pytest.raises(ValueError, match="digest mismatch"):
        store.get(result.run_id)


def test_postgres_audit_store_appends_and_verifies_events(
    postgres_engine: tuple[Any, str],
) -> None:
    from opmf.memory.audit import AuditEvent
    from opmf.memory.postgres import PostgresAuditStore

    engine, schema = postgres_engine
    store = PostgresAuditStore(engine=engine, schema=schema)
    experiment_id = "audit-" + uuid4().hex[:10]

    started = AuditEvent(
        operation="run",
        status="started",
        experiment_id=experiment_id,
        actor="ci-agent",
        occurred_at=datetime.now(UTC),
        metadata={"recipe": "minimal"},
    )
    finished = AuditEvent(
        operation="run",
        status="succeeded",
        experiment_id=experiment_id,
        actor="ci-agent",
        duration_ms=25,
        metadata={"result_status": "succeeded"},
    )

    assert store.record(started) == started.event_id
    assert store.record(finished) == finished.event_id

    events = store.list_events(experiment_id=experiment_id)
    assert [event["status"] for event in events] == ["succeeded", "started"]
    assert all(event["actor"] == "ci-agent" for event in events)
    assert events[0]["metadata"] == {"result_status": "succeeded"}


def test_postgres_agentos_supports_durable_queue_and_scheduler(
    postgres_engine: tuple[Any, str],
) -> None:
    from collections.abc import AsyncIterator, Iterator

    from agno.agent import Agent
    from agno.db.postgres import PostgresDb
    from agno.models.base import Model
    from agno.models.response import ModelResponse

    from opmf.integrations.agno_runtime import create_agent_os

    engine, schema = postgres_engine

    class NoCallModel(Model):
        def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
            raise AssertionError("The test must not call a model")

        async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
            raise AssertionError("The test must not call a model")

        def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
            raise AssertionError("The test must not call a model")
            yield ModelResponse()

        async def ainvoke_stream(
            self, *args: Any, **kwargs: Any
        ) -> AsyncIterator[ModelResponse]:
            raise AssertionError("The test must not call a model")
            yield ModelResponse()

        def _parse_provider_response(
            self, response: Any, **kwargs: Any
        ) -> ModelResponse:
            raise AssertionError("The test must not call a model")

        def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
            raise AssertionError("The test must not call a model")

    database = PostgresDb(db_engine=engine, db_schema=schema)
    agent = Agent(
        name="OPMF Postgres test",
        model=NoCallModel(id="opmf-postgres-no-call"),
        db=database,
    )
    runtime = create_agent_os(
        agents=[agent],
        db=database,
        scheduler=True,
        durable_queue=True,
        max_concurrency=2,
        tracing=False,
    )

    assert runtime.get_app() is not None
    assert database.db_schema == schema


def test_postgres_openevolve_run_roundtrip_duplicate_and_digest_detection(
    postgres_engine: tuple[Any, str],
) -> None:
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    from opmf.integrations.openevolve import OpenEvolveRunResult
    from opmf.memory.postgres import PostgresOpenEvolveRunStore

    engine, schema = postgres_engine
    store = PostgresOpenEvolveRunStore(engine=engine, schema=schema)
    result = OpenEvolveRunResult(
        run_id="opmf-openevolve-" + uuid4().hex,
        best_score=0.93,
        metrics={"combined_score": 0.93, "runtime": 0.12},
        best_code_path="/workspace/openevolve-runs/run-1/best_candidate.py",
        best_code_sha256="a" * 64,
        output_dir="/workspace/openevolve-runs/run-1",
    )

    assert store.save(result) == result.run_id
    expected = {
        "schema_version": 1,
        "run_id": result.run_id,
        "best_score": 0.93,
        "metrics": {"combined_score": 0.93, "runtime": 0.12},
        "best_code_path": result.best_code_path,
        "best_code_sha256": result.best_code_sha256,
        "output_dir": result.output_dir,
    }
    assert store.get(result.run_id) == expected
    assert store.load_all() == [expected]

    with pytest.raises(IntegrityError):
        store.save(result)

    with engine.begin() as connection:
        connection.execute(
            update(store.table)
            .where(store.table.c.run_id == result.run_id)
            .values(payload={**expected, "best_score": 0.01})
        )
    with pytest.raises(ValueError, match="digest mismatch"):
        store.get(result.run_id)


def test_postgres_openevolve_store_rejects_nonfinite_metrics(
    postgres_engine: tuple[Any, str],
) -> None:
    from opmf.integrations.openevolve import OpenEvolveRunResult
    from opmf.memory.postgres import PostgresOpenEvolveRunStore

    engine, schema = postgres_engine
    store = PostgresOpenEvolveRunStore(engine=engine, schema=schema)
    result = OpenEvolveRunResult(
        run_id="opmf-openevolve-invalid-" + uuid4().hex,
        best_score=0.93,
        metrics={"combined_score": float("nan")},
        best_code_path=None,
        best_code_sha256=None,
        output_dir="/workspace/openevolve-runs/invalid",
    )

    with pytest.raises(ValueError, match="Out of range float"):
        store.save(result)
