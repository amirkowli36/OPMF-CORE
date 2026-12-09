"""PostgreSQL-backed experiment history, OpenEvolve runs, and audit stores."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from datetime import UTC
from typing import TYPE_CHECKING, Any

from opmf.core.models import RunResult
from opmf.memory.audit import AuditEvent
from opmf.memory.jsonl import run_result_to_dict

if TYPE_CHECKING:
    from opmf.integrations.openevolve import OpenEvolveRunResult

try:
    from sqlalchemy import (
        Column,
        DateTime,
        Float,
        Integer,
        MetaData,
        SmallInteger,
        String,
        Table,
        Text,
        create_engine,
        func,
        insert,
        select,
    )
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.engine import Engine
except ImportError as exc:
    raise RuntimeError(
        "PostgreSQL stores require SQLAlchemy and psycopg; install opmf-core[postgres]."
    ) from exc


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _identifier(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{label} must be a valid PostgreSQL identifier")
    return value


def _canonical_json(value: Mapping[str, Any]) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _digest(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


class _PostgresStore:
    def __init__(
        self,
        *,
        db_url: str | None,
        engine: Engine | None,
        schema: str | None,
    ) -> None:
        if (db_url is None) == (engine is None):
            raise ValueError("provide exactly one of db_url or engine")
        self.schema = _identifier(schema, "schema")
        self._owns_engine = engine is None
        self.engine = engine or create_engine(db_url, pool_pre_ping=True)
        if self.engine.dialect.name != "postgresql":
            if self._owns_engine:
                self.engine.dispose()
            raise ValueError("Postgres stores require a PostgreSQL SQLAlchemy engine")
        if self.schema is not None:
            with self.engine.begin() as connection:
                connection.exec_driver_sql(
                    f'CREATE SCHEMA IF NOT EXISTS "{self.schema}"'
                )

    def close(self) -> None:
        """Dispose the engine only when this store created it."""
        if self._owns_engine:
            self.engine.dispose()


class PostgresHistoryStore(_PostgresStore):
    """Persist validated RunResult documents with a canonical SHA-256 digest."""

    def __init__(
        self,
        *,
        db_url: str | None = None,
        engine: Engine | None = None,
        schema: str | None = None,
        table_name: str = "opmf_run_history",
    ) -> None:
        super().__init__(db_url=db_url, engine=engine, schema=schema)
        table_name = _identifier(table_name, "table_name")
        assert table_name is not None
        self.metadata = MetaData(schema=self.schema)
        self.table = Table(
            table_name,
            self.metadata,
            Column("run_id", String(64), primary_key=True),
            Column("schema_version", SmallInteger, nullable=False),
            Column(
                "created_at",
                DateTime(timezone=True),
                nullable=False,
                server_default=func.now(),
            ),
            Column("evaluation_count", Integer, nullable=False),
            Column("generations_completed", Integer, nullable=False),
            Column("stop_reason", Text, nullable=False),
            Column("evaluator_name", Text, nullable=False),
            Column("payload", JSONB, nullable=False),
            Column("payload_sha256", String(64), nullable=False),
        )
        self.metadata.create_all(self.engine)

    def save(self, result: RunResult) -> str:
        """Insert one immutable run document; duplicate run IDs are rejected."""
        document = run_result_to_dict(result)
        values = {
            "run_id": result.run_id,
            "schema_version": document["schema_version"],
            "evaluation_count": result.evaluation_count,
            "generations_completed": result.generations_completed,
            "stop_reason": result.stop_reason,
            "evaluator_name": result.evaluator_name,
            "payload": document,
            "payload_sha256": _digest(document),
        }
        with self.engine.begin() as connection:
            connection.execute(insert(self.table).values(**values))
        return result.run_id

    def get(self, run_id: str) -> dict[str, Any] | None:
        """Load and verify one run document."""
        with self.engine.connect() as connection:
            row = connection.execute(
                select(self.table.c.payload, self.table.c.payload_sha256).where(
                    self.table.c.run_id == run_id
                )
            ).mappings().one_or_none()
        if row is None:
            return None
        return self._verified_payload(row["payload"], row["payload_sha256"], run_id)

    def load_all(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        """Load run documents in creation order, verifying every digest."""
        if limit is not None and (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100_000
        ):
            raise ValueError("limit must be an integer between 1 and 100000")
        statement = select(
            self.table.c.run_id,
            self.table.c.payload,
            self.table.c.payload_sha256,
        ).order_by(self.table.c.created_at.asc(), self.table.c.run_id.asc())
        if limit is not None:
            statement = statement.limit(limit)
        with self.engine.connect() as connection:
            rows = connection.execute(statement).mappings().all()
        return [
            self._verified_payload(row["payload"], row["payload_sha256"], row["run_id"])
            for row in rows
        ]

    @staticmethod
    def _verified_payload(
        payload: Any, expected_digest: str, run_id: str
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise TypeError(f"Invalid stored run payload for {run_id}")
        if _digest(payload) != expected_digest:
            raise ValueError(f"Stored run payload digest mismatch for {run_id}")
        if (
            payload.get("schema_version") != 1
            or payload.get("run_id") != run_id
            or not isinstance(payload.get("history"), list)
            or payload.get("evaluation_count") != len(payload["history"])
        ):
            raise ValueError(f"Invalid stored run document for {run_id}")
        return payload


class PostgresOpenEvolveRunStore(_PostgresStore):
    """Persist immutable OpenEvolve summaries separately from numeric RunResult."""

    def __init__(
        self,
        *,
        db_url: str | None = None,
        engine: Engine | None = None,
        schema: str | None = None,
        table_name: str = "opmf_openevolve_runs",
    ) -> None:
        super().__init__(db_url=db_url, engine=engine, schema=schema)
        table_name = _identifier(table_name, "table_name")
        assert table_name is not None
        self.metadata = MetaData(schema=self.schema)
        self.table = Table(
            table_name,
            self.metadata,
            Column("run_id", String(128), primary_key=True),
            Column(
                "created_at",
                DateTime(timezone=True),
                nullable=False,
                server_default=func.now(),
            ),
            Column("best_score", Float, nullable=False),
            Column("best_code_sha256", String(64), nullable=True),
            Column("payload", JSONB, nullable=False),
            Column("payload_sha256", String(64), nullable=False),
        )
        self.metadata.create_all(self.engine)

    @staticmethod
    def _payload(result: OpenEvolveRunResult) -> dict[str, Any]:
        run_id = result.run_id
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            raise ValueError("OpenEvolve result has an invalid run_id")
        if (
            isinstance(result.best_score, bool)
            or not isinstance(result.best_score, (int, float))
            or not math.isfinite(float(result.best_score))
        ):
            raise ValueError("OpenEvolve result best_score must be finite")
        if not isinstance(result.metrics, Mapping):
            raise TypeError("OpenEvolve result metrics must be a mapping")
        metrics_json = _canonical_json(dict(result.metrics))
        metrics = json.loads(metrics_json)
        if result.best_code_path is not None and not isinstance(result.best_code_path, str):
            raise TypeError("best_code_path must be a string or None")
        if result.best_code_sha256 is not None and (
            not isinstance(result.best_code_sha256, str)
            or not _SHA256.fullmatch(result.best_code_sha256)
        ):
            raise ValueError("best_code_sha256 must be a lowercase SHA-256 digest or None")
        if not isinstance(result.output_dir, str) or not result.output_dir:
            raise ValueError("output_dir must be a non-empty string")
        return {
            "schema_version": 1,
            "run_id": run_id,
            "best_score": float(result.best_score),
            "metrics": metrics,
            "best_code_path": result.best_code_path,
            "best_code_sha256": result.best_code_sha256,
            "output_dir": result.output_dir,
        }

    def save(self, result: OpenEvolveRunResult) -> str:
        """Insert one immutable OpenEvolve summary; duplicate IDs are rejected."""
        document = self._payload(result)
        values = {
            "run_id": result.run_id,
            "best_score": document["best_score"],
            "best_code_sha256": document["best_code_sha256"],
            "payload": document,
            "payload_sha256": _digest(document),
        }
        with self.engine.begin() as connection:
            connection.execute(insert(self.table).values(**values))
        return result.run_id

    def get(self, run_id: str) -> dict[str, Any] | None:
        """Load and verify a run summary."""
        with self.engine.connect() as connection:
            row = connection.execute(
                select(self.table.c.payload, self.table.c.payload_sha256).where(
                    self.table.c.run_id == run_id
                )
            ).mappings().one_or_none()
        if row is None:
            return None
        return self._verified_payload(row["payload"], row["payload_sha256"], run_id)

    def load_all(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Load newest summaries first, verifying each digest."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError("limit must be an integer between 1 and 10000")
        statement = select(
            self.table.c.run_id,
            self.table.c.payload,
            self.table.c.payload_sha256,
        ).order_by(self.table.c.created_at.desc(), self.table.c.run_id.desc())
        with self.engine.connect() as connection:
            rows = connection.execute(statement.limit(limit)).mappings().all()
        return [
            self._verified_payload(row["payload"], row["payload_sha256"], row["run_id"])
            for row in rows
        ]

    @staticmethod
    def _verified_payload(
        payload: Any, expected_digest: str, run_id: str
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise TypeError(f"Invalid stored OpenEvolve payload for {run_id}")
        if _digest(payload) != expected_digest:
            raise ValueError(f"Stored OpenEvolve payload digest mismatch for {run_id}")
        if (
            payload.get("schema_version") != 1
            or payload.get("run_id") != run_id
            or not isinstance(payload.get("metrics"), dict)
            or not isinstance(payload.get("best_score"), (int, float))
            or not math.isfinite(float(payload["best_score"]))
            or not isinstance(payload.get("output_dir"), str)
        ):
            raise ValueError(f"Invalid stored OpenEvolve summary for {run_id}")
        return payload


class PostgresAuditStore(_PostgresStore):
    """Append-only audit events for ARSI/AgentOS operations."""

    def __init__(
        self,
        *,
        db_url: str | None = None,
        engine: Engine | None = None,
        schema: str | None = None,
        table_name: str = "opmf_audit_events",
    ) -> None:
        super().__init__(db_url=db_url, engine=engine, schema=schema)
        table_name = _identifier(table_name, "table_name")
        assert table_name is not None
        self.metadata = MetaData(schema=self.schema)
        self.table = Table(
            table_name,
            self.metadata,
            Column("event_id", String(36), primary_key=True),
            Column("occurred_at", DateTime(timezone=True), nullable=False),
            Column("operation", String(64), nullable=False),
            Column("status", String(24), nullable=False),
            Column("experiment_id", String(128), nullable=True),
            Column("actor", String(128), nullable=False),
            Column("duration_ms", Integer, nullable=False),
            Column("error_type", String(128), nullable=True),
            Column("metadata", JSONB, nullable=False),
            Column("event_sha256", String(64), nullable=False),
        )
        self.metadata.create_all(self.engine)

    def record(self, event: AuditEvent) -> str:
        """Append one event; this store deliberately exposes no update/delete API."""
        if not isinstance(event, AuditEvent):
            raise TypeError("event must be an AuditEvent")
        document = {
            "event_id": event.event_id,
            "occurred_at": event.occurred_at.isoformat(),
            "operation": event.operation,
            "status": event.status,
            "experiment_id": event.experiment_id,
            "actor": event.actor,
            "duration_ms": event.duration_ms,
            "error_type": event.error_type,
            "metadata": dict(event.metadata),
        }
        values = {
            **document,
            "occurred_at": event.occurred_at,
            "metadata": dict(event.metadata),
            "event_sha256": _digest(document),
        }
        with self.engine.begin() as connection:
            connection.execute(insert(self.table).values(**values))
        return event.event_id

    def list_events(
        self,
        *,
        experiment_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return newest audit events first and verify each event digest."""
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 10_000
        ):
            raise ValueError("limit must be an integer between 1 and 10000")
        statement = select(self.table).order_by(
            self.table.c.occurred_at.desc(), self.table.c.event_id.desc()
        )
        if experiment_id is not None:
            statement = statement.where(self.table.c.experiment_id == experiment_id)
        with self.engine.connect() as connection:
            rows = connection.execute(statement.limit(limit)).mappings().all()

        events: list[dict[str, Any]] = []
        for row in rows:
            document = {
                "event_id": row["event_id"],
                "occurred_at": row["occurred_at"].astimezone(UTC).isoformat(),
                "operation": row["operation"],
                "status": row["status"],
                "experiment_id": row["experiment_id"],
                "actor": row["actor"],
                "duration_ms": row["duration_ms"],
                "error_type": row["error_type"],
                "metadata": row["metadata"],
            }
            if _digest(document) != row["event_sha256"]:
                raise ValueError(f"Stored audit event digest mismatch for {row['event_id']}")
            events.append(document)
        return events
