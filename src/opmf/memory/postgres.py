"""PostgreSQL-backed experiment history, OpenEvolve runs, and audit stores."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from opmf.core.models import RunResult
from opmf.memory.audit import AuditEvent
from opmf.memory.jobs import (
    IdempotencyConflictError,
    Job,
    LeaseLostError,
    normalize_json_mapping,
    validate_idempotency_key,
    validate_job_id,
    validate_job_type,
)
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
        and_,
        create_engine,
        func,
        insert,
        or_,
        select,
        update,
    )
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.engine import Engine
except ImportError as exc:
    raise RuntimeError(
        "PostgreSQL stores require SQLAlchemy and psycopg; install opmf-core[postgres]."
    ) from exc


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_WORKER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_ERROR_TYPE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,127}$")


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


class PostgresJobStore(_PostgresStore):
    """Persist idempotent jobs and atomically claim them with PostgreSQL row locks."""

    def __init__(
        self,
        *,
        db_url: str | None = None,
        engine: Engine | None = None,
        schema: str | None = None,
        table_name: str = "opmf_jobs",
    ) -> None:
        super().__init__(db_url=db_url, engine=engine, schema=schema)
        table_name = _identifier(table_name, "table_name")
        assert table_name is not None
        self.metadata = MetaData(schema=self.schema)
        self.table = Table(
            table_name,
            self.metadata,
            Column("job_id", String(36), primary_key=True),
            Column("job_type", String(80), nullable=False),
            Column("idempotency_key", String(160), nullable=False, unique=True),
            Column("payload", JSONB, nullable=False),
            Column("status", String(16), nullable=False),
            Column("attempts", Integer, nullable=False),
            Column("max_attempts", Integer, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
            Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
            Column("available_at", DateTime(timezone=True), nullable=False),
            Column("claimed_by", String(128), nullable=True),
            Column("lease_expires_at", DateTime(timezone=True), nullable=True),
            Column("result", JSONB, nullable=True),
            Column("last_error_type", String(128), nullable=True),
        )
        self.metadata.create_all(self.engine)

    def enqueue(
        self,
        job_type: str,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str,
        max_attempts: int = 3,
        available_at: datetime | None = None,
    ) -> Job:
        """Insert a job or return the original job for the same idempotency key."""
        checked_type = validate_job_type(job_type)
        checked_key = validate_idempotency_key(idempotency_key)
        document = normalize_json_mapping(payload, label="job payload")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
            raise TypeError("max_attempts must be an integer")
        if not 1 <= max_attempts <= 10:
            raise ValueError("max_attempts must be between 1 and 10")
        now = datetime.now(UTC)
        ready_at = available_at or now
        if not isinstance(ready_at, datetime) or ready_at.tzinfo is None:
            raise ValueError("available_at must be timezone-aware")
        values = {
            "job_id": str(uuid4()),
            "job_type": checked_type,
            "idempotency_key": checked_key,
            "payload": document,
            "status": "queued",
            "attempts": 0,
            "max_attempts": max_attempts,
            "available_at": ready_at.astimezone(UTC),
            "updated_at": now,
        }
        with self.engine.begin() as connection:
            inserted = connection.execute(
                pg_insert(self.table)
                .values(**values)
                .on_conflict_do_nothing(index_elements=[self.table.c.idempotency_key])
                .returning(self.table.c.job_id)
            ).scalar_one_or_none()
            if inserted is not None:
                row = connection.execute(
                    select(self.table).where(self.table.c.job_id == inserted)
                ).mappings().one()
            else:
                row = connection.execute(
                    select(self.table)
                    .where(self.table.c.idempotency_key == checked_key)
                    .with_for_update()
                ).mappings().one()
                if (
                    row["job_type"] != checked_type
                    or row["payload"] != document
                    or row["max_attempts"] != max_attempts
                ):
                    raise IdempotencyConflictError(
                        "idempotency_key already belongs to a different job request"
                    )
            return self._from_row(row)

    def claim_next(self, worker_id: str, *, lease_seconds: int) -> Job | None:
        """Claim the oldest ready job, reclaiming expired leases when safe."""
        if not isinstance(worker_id, str) or not _WORKER_ID.fullmatch(worker_id):
            raise ValueError("worker_id must be 1-128 safe characters")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int):
            raise TypeError("lease_seconds must be an integer")
        if not 3 <= lease_seconds <= 86_400:
            raise ValueError("lease_seconds must be between 3 and 86400")
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=lease_seconds)
        with self.engine.begin() as connection:
            connection.execute(
                update(self.table)
                .where(
                    self.table.c.status == "running",
                    self.table.c.lease_expires_at <= now,
                    self.table.c.attempts >= self.table.c.max_attempts,
                )
                .values(
                    status="failed",
                    claimed_by=None,
                    lease_expires_at=None,
                    last_error_type="LeaseExpired",
                    updated_at=now,
                )
            )
            statement = (
                select(self.table)
                .where(
                    self.table.c.attempts < self.table.c.max_attempts,
                    or_(
                        and_(
                            self.table.c.status == "queued",
                            self.table.c.available_at <= now,
                        ),
                        and_(
                            self.table.c.status == "running",
                            self.table.c.lease_expires_at <= now,
                        ),
                    ),
                )
                .order_by(
                    self.table.c.available_at.asc(),
                    self.table.c.created_at.asc(),
                    self.table.c.job_id.asc(),
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            row = connection.execute(statement).mappings().one_or_none()
            if row is None:
                return None
            claimed = connection.execute(
                update(self.table)
                .where(self.table.c.job_id == row["job_id"])
                .values(
                    status="running",
                    attempts=self.table.c.attempts + 1,
                    claimed_by=worker_id,
                    lease_expires_at=expires_at,
                    updated_at=now,
                )
                .returning(self.table)
            ).mappings().one()
            return self._from_row(claimed)

    def renew_lease(
        self, job_id: str, worker_id: str, *, lease_seconds: int
    ) -> bool:
        validate_job_id(job_id)
        if not isinstance(worker_id, str) or not _WORKER_ID.fullmatch(worker_id):
            raise ValueError("worker_id must be 1-128 safe characters")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int):
            raise TypeError("lease_seconds must be an integer")
        if not 3 <= lease_seconds <= 86_400:
            raise ValueError("lease_seconds must be between 3 and 86400")
        now = datetime.now(UTC)
        with self.engine.begin() as connection:
            result = connection.execute(
                update(self.table)
                .where(
                    self.table.c.job_id == job_id,
                    self.table.c.status == "running",
                    self.table.c.claimed_by == worker_id,
                    self.table.c.lease_expires_at > now,
                )
                .values(
                    lease_expires_at=now + timedelta(seconds=lease_seconds),
                    updated_at=now,
                )
            )
        return result.rowcount == 1

    def complete(
        self, job_id: str, worker_id: str, result: Mapping[str, Any]
    ) -> None:
        """Complete a job only when the caller still owns its running lease."""
        validate_job_id(job_id)
        if not isinstance(worker_id, str) or not _WORKER_ID.fullmatch(worker_id):
            raise ValueError("worker_id must be 1-128 safe characters")
        document = normalize_json_mapping(result, label="job result")
        now = datetime.now(UTC)
        with self.engine.begin() as connection:
            updated = connection.execute(
                update(self.table)
                .where(
                    self.table.c.job_id == job_id,
                    self.table.c.status == "running",
                    self.table.c.claimed_by == worker_id,
                    self.table.c.lease_expires_at > now,
                )
                .values(
                    status="succeeded",
                    result=document,
                    claimed_by=None,
                    lease_expires_at=None,
                    last_error_type=None,
                    updated_at=now,
                )
            )
        if updated.rowcount != 1:
            raise LeaseLostError(f"worker {worker_id} no longer owns job {job_id}")

    def fail(
        self,
        job_id: str,
        worker_id: str,
        *,
        error_type: str,
        retry_delay_seconds: int,
    ) -> str:
        """Release a failed job for retry or mark it terminal after its final try."""
        validate_job_id(job_id)
        if not isinstance(worker_id, str) or not _WORKER_ID.fullmatch(worker_id):
            raise ValueError("worker_id must be 1-128 safe characters")
        if not isinstance(error_type, str) or not _ERROR_TYPE.fullmatch(error_type):
            raise ValueError("error_type must be a safe exception type name")
        if (
            isinstance(retry_delay_seconds, bool)
            or not isinstance(retry_delay_seconds, int)
            or not 0 <= retry_delay_seconds <= 86_400
        ):
            raise ValueError("retry_delay_seconds must be between 0 and 86400")
        now = datetime.now(UTC)
        with self.engine.begin() as connection:
            row = connection.execute(
                select(self.table.c.attempts, self.table.c.max_attempts)
                .where(
                    self.table.c.job_id == job_id,
                    self.table.c.status == "running",
                    self.table.c.claimed_by == worker_id,
                    self.table.c.lease_expires_at > now,
                )
                .with_for_update()
            ).mappings().one_or_none()
            if row is None:
                raise LeaseLostError(f"worker {worker_id} no longer owns job {job_id}")
            status = "failed" if row["attempts"] >= row["max_attempts"] else "queued"
            connection.execute(
                update(self.table)
                .where(self.table.c.job_id == job_id)
                .values(
                    status=status,
                    available_at=now + timedelta(seconds=retry_delay_seconds),
                    claimed_by=None,
                    lease_expires_at=None,
                    last_error_type=error_type,
                    updated_at=now,
                )
            )
        return status

    def get(self, job_id: str) -> Job | None:
        """Load one job without exposing secrets or internal database objects."""
        validate_job_id(job_id)
        with self.engine.connect() as connection:
            row = connection.execute(
                select(self.table).where(self.table.c.job_id == job_id)
            ).mappings().one_or_none()
        return None if row is None else self._from_row(row)

    @staticmethod
    def _from_row(row: Mapping[str, Any]) -> Job:
        return Job(
            job_id=row["job_id"],
            job_type=row["job_type"],
            idempotency_key=row["idempotency_key"],
            payload=row["payload"],
            status=row["status"],
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            available_at=row["available_at"],
            claimed_by=row["claimed_by"],
            lease_expires_at=row["lease_expires_at"],
            result=row["result"],
            last_error_type=row["last_error_type"],
        )
