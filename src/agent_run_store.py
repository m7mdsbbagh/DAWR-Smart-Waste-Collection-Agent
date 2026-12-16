"""Durable idempotency registry for local DAWR Agent runs.

This store is intentionally separate from plan drafts. It records only the
request fingerprint, run lifecycle state, and a completed response needed to
recover from a disconnected HTTP client. It never grants execution authority.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{64}$")
MAX_AGENT_RUN_RESPONSE_BYTES = 2_000_000
STALE_RUNNING_AFTER = timedelta(minutes=30)
DEFAULT_AGENT_RUN_DB = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "agent_runs"
    / "agent_runs.sqlite3"
)


class AgentRunStoreError(RuntimeError):
    pass


class AgentRunNotFoundError(AgentRunStoreError):
    pass


class AgentRunConflictError(AgentRunStoreError):
    pass


class AgentRunStore:
    """SQLite-backed request idempotency and completion-recovery store."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is not None and str(path) == ":memory:":
            raise ValueError("A durable file path is required for Agent runs")
        self.path = Path(path) if path is not None else DEFAULT_AGENT_RUN_DB
        self.path = self.path.expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS agent_runs (
                    idempotency_key TEXT PRIMARY KEY,
                    request_sha256 TEXT NOT NULL,
                    run_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL CHECK (
                        status IN ('running', 'completed', 'failed', 'interrupted')
                    ),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    response_json TEXT,
                    error_code TEXT
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS ix_agent_runs_status_updated "
                "ON agent_runs(status, updated_at DESC)"
            )

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _key(value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Idempotency key must be a UUID")
        try:
            return str(uuid.UUID(value))
        except (ValueError, AttributeError, TypeError) as exc:
            raise ValueError("Idempotency key must be a UUID") from exc

    @staticmethod
    def _fingerprint(value: str) -> str:
        if not isinstance(value, str) or not FINGERPRINT_PATTERN.fullmatch(value):
            raise ValueError("Request fingerprint must be a SHA-256 hex digest")
        return value

    @staticmethod
    def _record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "idempotency_key": row["idempotency_key"],
            "request_sha256": row["request_sha256"],
            "run_id": row["run_id"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "response": json.loads(row["response_json"]) if row["response_json"] else None,
            "error_code": row["error_code"],
        }

    def claim(
        self,
        idempotency_key: str,
        request_sha256: str,
        *,
        run_id: str,
    ) -> tuple[dict[str, Any], bool]:
        key = self._key(idempotency_key)
        fingerprint = self._fingerprint(request_sha256)
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("Run ID is required")
        now = self._now().isoformat()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                ).fetchone()
                if row is not None:
                    if row["request_sha256"] != fingerprint:
                        raise AgentRunConflictError(
                            "Idempotency key was already used for a different request"
                        )
                    connection.commit()
                    return self._record(row), False
                connection.execute(
                    """INSERT INTO agent_runs (
                        idempotency_key, request_sha256, run_id, status,
                        created_at, updated_at, response_json, error_code
                    ) VALUES (?, ?, ?, 'running', ?, ?, NULL, NULL)""",
                    (key, fingerprint, run_id, now, now),
                )
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                ).fetchone()
                connection.commit()
                return self._record(row), True
            except Exception:
                connection.rollback()
                raise

    def release_unstarted(self, idempotency_key: str) -> bool:
        key = self._key(idempotency_key)
        with closing(self._connect()) as connection:
            cursor = connection.execute(
                "DELETE FROM agent_runs WHERE idempotency_key=? AND status='running'",
                (key,),
            )
            return cursor.rowcount == 1

    def complete(self, idempotency_key: str, response: dict[str, Any]) -> dict[str, Any]:
        key = self._key(idempotency_key)
        if not isinstance(response, dict):
            raise TypeError("Agent response must be an object")
        encoded = json.dumps(
            response, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        )
        if len(encoded.encode("utf-8")) > MAX_AGENT_RUN_RESPONSE_BYTES:
            raise ValueError("Agent response exceeds the idempotency-store size limit")
        now = self._now().isoformat()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                ).fetchone()
                if row is None:
                    raise AgentRunNotFoundError("Agent run was not found")
                if row["status"] == "completed":
                    connection.commit()
                    return self._record(row)
                if row["status"] != "running":
                    raise AgentRunConflictError("Agent run is no longer active")
                connection.execute(
                    """UPDATE agent_runs SET status='completed', updated_at=?,
                       response_json=?, error_code=NULL WHERE idempotency_key=?""",
                    (now, encoded, key),
                )
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                ).fetchone()
                connection.commit()
                return self._record(row)
            except Exception:
                connection.rollback()
                raise

    def fail(self, idempotency_key: str, error_code: str) -> dict[str, Any]:
        key = self._key(idempotency_key)
        if not isinstance(error_code, str) or not error_code.strip() or len(error_code) > 80:
            raise ValueError("Error code must contain 1 to 80 characters")
        now = self._now().isoformat()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                ).fetchone()
                if row is None:
                    raise AgentRunNotFoundError("Agent run was not found")
                if row["status"] == "completed":
                    raise AgentRunConflictError("Completed Agent run cannot be marked failed")
                connection.execute(
                    """UPDATE agent_runs SET status='failed', updated_at=?,
                       response_json=NULL, error_code=? WHERE idempotency_key=?""",
                    (now, error_code.strip(), key),
                )
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                ).fetchone()
                connection.commit()
                return self._record(row)
            except Exception:
                connection.rollback()
                raise

    def get(self, idempotency_key: str) -> dict[str, Any]:
        key = self._key(idempotency_key)
        now = self._now()
        stale_before = (now - STALE_RUNNING_AFTER).isoformat()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                ).fetchone()
                if row is None:
                    raise AgentRunNotFoundError("Agent run was not found")
                if row["status"] == "running" and row["updated_at"] < stale_before:
                    connection.execute(
                        """UPDATE agent_runs SET status='interrupted', updated_at=?,
                           error_code='agent_run_interrupted' WHERE idempotency_key=?
                           AND status='running'""",
                        (now.isoformat(), key),
                    )
                    row = connection.execute(
                        "SELECT * FROM agent_runs WHERE idempotency_key=?", (key,)
                    ).fetchone()
                connection.commit()
                return self._record(row)
            except Exception:
                connection.rollback()
                raise
