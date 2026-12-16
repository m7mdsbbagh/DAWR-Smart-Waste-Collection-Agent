"""Durable, local-only storage for validated DAWR demonstration plan drafts.

This store is deliberately separate from the operational PostgreSQL schema.
It persists synthetic MVP artifacts and human review decisions only; it never
activates routes, dispatches vehicles, or mutates operational records.
"""

from __future__ import annotations

import hashlib
from contextlib import closing
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4


DraftDecision = Literal["approved", "rejected"]
DRAFT_STATUSES = frozenset({"pending_approval", "approved", "rejected"})
MAX_DRAFT_PAYLOAD_BYTES = 1_000_000
FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{64}$")
DEFAULT_STORE_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "agent_runs"
    / "plan_drafts.sqlite3"
)


class DraftStoreError(RuntimeError):
    """Base error for safe, expected plan-draft store failures."""


class DraftNotFoundError(DraftStoreError):
    pass


class DraftConflictError(DraftStoreError):
    pass


class StaleDraftError(DraftConflictError):
    pass


class PlanDraftStore:
    """Transactional SQLite store for synthetic plan drafts and review audit."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is not None and str(path) == ":memory:":
            raise ValueError("A durable file path is required for plan drafts")
        self.path = Path(path) if path is not None else DEFAULT_STORE_PATH
        self.path = self.path.expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path,
            timeout=5.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS plan_drafts (
                    draft_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL UNIQUE,
                    scenario_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('pending_approval', 'approved', 'rejected')
                    ),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    version INTEGER NOT NULL CHECK (version >= 1),
                    snapshot_fingerprint TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    decision_actor TEXT,
                    decision_at TEXT,
                    decision_note TEXT
                );

                CREATE INDEX IF NOT EXISTS ix_plan_drafts_status_created
                    ON plan_drafts(status, created_at DESC);

                CREATE TABLE IF NOT EXISTS plan_draft_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    draft_id TEXT NOT NULL REFERENCES plan_drafts(draft_id),
                    event_type TEXT NOT NULL CHECK (
                        event_type IN ('created', 'approved', 'rejected')
                    ),
                    actor TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    snapshot_fingerprint TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS ix_plan_draft_events_draft
                    ON plan_draft_events(draft_id, event_id);
                """
            )

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _canonical_payload(payload: dict[str, Any]) -> tuple[str, str]:
        if not isinstance(payload, dict):
            raise TypeError("Draft payload must be an object")
        try:
            encoded = json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Draft payload must contain finite JSON values") from exc
        raw = encoded.encode("utf-8")
        if len(raw) > MAX_DRAFT_PAYLOAD_BYTES:
            raise ValueError("Draft payload exceeds the size limit")
        return encoded, hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _validate_actor(actor: str) -> str:
        if not isinstance(actor, str):
            raise TypeError("Decision actor must be text")
        normalized = actor.strip()
        if not normalized or len(normalized) > 80:
            raise ValueError("Decision actor must contain 1 to 80 characters")
        return normalized

    @staticmethod
    def _validate_fingerprint(value: str) -> str:
        if not isinstance(value, str) or not FINGERPRINT_PATTERN.fullmatch(value):
            raise ValueError("Snapshot fingerprint must be a SHA-256 hex digest")
        return value

    @staticmethod
    def _validate_plan_payload(payload: dict[str, Any]) -> tuple[str, str]:
        plan_id = payload.get("plan_id")
        validation = payload.get("validation")
        if not isinstance(plan_id, str) or not plan_id.strip():
            raise ValueError("A plan ID is required")
        if payload.get("valid") is not True:
            raise DraftConflictError("Only a valid plan can be saved as a draft")
        if not isinstance(validation, dict) or validation.get("valid") is not True:
            raise DraftConflictError("Independent validation must explicitly pass")
        if payload.get("simulation") is not True:
            raise DraftConflictError("This local MVP store accepts synthetic simulations only")
        if payload.get("data_provenance") != "synthetic":
            raise DraftConflictError("Plan provenance must be explicitly synthetic")
        if payload.get("collection_mode") != "simulation":
            raise DraftConflictError("Plan collection mode must be simulation")
        if payload.get("execution_authorized") is not False:
            raise DraftConflictError("A draft must not carry execution authority")
        return plan_id.strip(), str(payload.get("scenario_id") or "synthetic")

    @staticmethod
    def _record(row: sqlite3.Row, *, include_payload: bool) -> dict[str, Any]:
        record = {
            "draft_id": row["draft_id"],
            "plan_id": row["plan_id"],
            "scenario_id": row["scenario_id"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "version": row["version"],
            "snapshot_fingerprint": row["snapshot_fingerprint"],
            "payload_sha256": row["payload_sha256"],
            "decision_actor": row["decision_actor"],
            "decision_at": row["decision_at"],
            "decision_note": row["decision_note"],
            "execution_authorized": False,
            "approval_scope": "synthetic_demo_draft_only",
        }
        if include_payload:
            record["payload"] = json.loads(row["payload_json"])
        return record

    def create_draft(
        self,
        payload: dict[str, Any],
        *,
        snapshot_fingerprint: str,
        actor: str = "dawr_agent",
    ) -> dict[str, Any]:
        """Persist one independently validated synthetic plan, idempotently."""
        plan_id, scenario_id = self._validate_plan_payload(payload)
        fingerprint = self._validate_fingerprint(snapshot_fingerprint)
        normalized_actor = self._validate_actor(actor)
        payload_json, payload_hash = self._canonical_payload(payload)
        now = self._utc_now()
        draft_id = str(uuid4())

        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT * FROM plan_drafts WHERE plan_id = ?",
                    (plan_id,),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["payload_sha256"] != payload_hash
                        or existing["snapshot_fingerprint"] != fingerprint
                    ):
                        raise DraftConflictError(
                            "This plan ID already exists with different content"
                        )
                    connection.commit()
                    return self._record(existing, include_payload=True)

                connection.execute(
                    """
                    INSERT INTO plan_drafts (
                        draft_id, plan_id, scenario_id, status,
                        created_at, updated_at, version,
                        snapshot_fingerprint, payload_sha256, payload_json
                    ) VALUES (?, ?, ?, 'pending_approval', ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        draft_id,
                        plan_id,
                        scenario_id,
                        now,
                        now,
                        fingerprint,
                        payload_hash,
                        payload_json,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO plan_draft_events (
                        draft_id, event_type, actor, created_at,
                        from_status, to_status, version,
                        snapshot_fingerprint, payload_sha256
                    ) VALUES (?, 'created', ?, ?, NULL, 'pending_approval', 1, ?, ?)
                    """,
                    (draft_id, normalized_actor, now, fingerprint, payload_hash),
                )
                row = connection.execute(
                    "SELECT * FROM plan_drafts WHERE draft_id = ?",
                    (draft_id,),
                ).fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise

        return self._record(row, include_payload=True)

    def get_draft(self, draft_id: str, *, include_payload: bool = True) -> dict[str, Any]:
        if not isinstance(draft_id, str) or not draft_id.strip():
            raise ValueError("Draft ID is required")
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM plan_drafts WHERE draft_id = ?",
                (draft_id.strip(),),
            ).fetchone()
        if row is None:
            raise DraftNotFoundError("Draft was not found")
        return self._record(row, include_payload=include_payload)

    def list_drafts(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
        include_payload: bool = False,
    ) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("Limit must be an integer between 1 and 200")
        if status is not None and (
            not isinstance(status, str) or status not in DRAFT_STATUSES
        ):
            raise ValueError("Unsupported draft status")
        query = "SELECT * FROM plan_drafts"
        parameters: tuple[Any, ...] = ()
        if status is not None:
            query += " WHERE status = ?"
            parameters = (status,)
        query += " ORDER BY created_at DESC, draft_id DESC LIMIT ?"
        parameters = (*parameters, limit)
        with closing(self._connect()) as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._record(row, include_payload=include_payload) for row in rows]

    def decide_draft(
        self,
        draft_id: str,
        decision: DraftDecision,
        *,
        expected_version: int,
        expected_snapshot_fingerprint: str,
        current_snapshot_fingerprint: str,
        actor: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Record an explicit human decision with optimistic freshness checks."""
        if not isinstance(decision, str) or decision not in {"approved", "rejected"}:
            raise ValueError("Decision must be 'approved' or 'rejected'")
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
            raise ValueError("Expected version must be a positive integer")
        expected_fingerprint = self._validate_fingerprint(expected_snapshot_fingerprint)
        current_fingerprint = self._validate_fingerprint(current_snapshot_fingerprint)
        normalized_actor = self._validate_actor(actor)
        normalized_note = None
        if note is not None:
            if not isinstance(note, str) or len(note) > 500:
                raise ValueError("Decision note must be text up to 500 characters")
            normalized_note = note.strip() or None
        if not isinstance(draft_id, str) or not draft_id.strip():
            raise ValueError("Draft ID is required")

        now = self._utc_now()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM plan_drafts WHERE draft_id = ?",
                    (draft_id.strip(),),
                ).fetchone()
                if row is None:
                    raise DraftNotFoundError("Draft was not found")
                if row["status"] != "pending_approval":
                    raise DraftConflictError("Draft is no longer awaiting approval")
                if row["version"] != expected_version:
                    raise StaleDraftError("Draft version changed; refresh before deciding")
                if (
                    row["snapshot_fingerprint"] != expected_fingerprint
                    or current_fingerprint != expected_fingerprint
                ):
                    raise StaleDraftError("Planning data changed; regenerate the draft")

                new_version = expected_version + 1
                connection.execute(
                    """
                    UPDATE plan_drafts
                    SET status = ?, updated_at = ?, version = ?,
                        decision_actor = ?, decision_at = ?, decision_note = ?
                    WHERE draft_id = ? AND status = 'pending_approval' AND version = ?
                    """,
                    (
                        decision,
                        now,
                        new_version,
                        normalized_actor,
                        now,
                        normalized_note,
                        draft_id.strip(),
                        expected_version,
                    ),
                )
                if connection.execute("SELECT changes()").fetchone()[0] != 1:
                    raise StaleDraftError("Draft changed during the decision")
                connection.execute(
                    """
                    INSERT INTO plan_draft_events (
                        draft_id, event_type, actor, created_at,
                        from_status, to_status, version,
                        snapshot_fingerprint, payload_sha256
                    ) VALUES (?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?)
                    """,
                    (
                        draft_id.strip(),
                        decision,
                        normalized_actor,
                        now,
                        decision,
                        new_version,
                        expected_fingerprint,
                        row["payload_sha256"],
                    ),
                )
                updated = connection.execute(
                    "SELECT * FROM plan_drafts WHERE draft_id = ?",
                    (draft_id.strip(),),
                ).fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise

        return self._record(updated, include_payload=True)

    def list_events(self, draft_id: str) -> list[dict[str, Any]]:
        if not isinstance(draft_id, str) or not draft_id.strip():
            raise ValueError("Draft ID is required")
        with closing(self._connect()) as connection:
            exists = connection.execute(
                "SELECT 1 FROM plan_drafts WHERE draft_id = ?",
                (draft_id.strip(),),
            ).fetchone()
            if exists is None:
                raise DraftNotFoundError("Draft was not found")
            rows = connection.execute(
                """
                SELECT event_id, event_type, actor, created_at,
                       from_status, to_status, version,
                       snapshot_fingerprint, payload_sha256
                FROM plan_draft_events
                WHERE draft_id = ? ORDER BY event_id
                """,
                (draft_id.strip(),),
            ).fetchall()
        return [dict(row) for row in rows]


def planning_snapshot_fingerprint(
    planning: Any,
    *,
    scenario_id: str,
    data_provenance: str,
    collection_mode: str,
) -> str:
    """Hash the immutable planning inputs, not model prose or solver output."""
    payload = {
        "scenario_id": scenario_id,
        "data_provenance": data_provenance,
        "collection_mode": collection_mode,
        "jobs": [
            {
                "container_id": job.container_id,
                "code": job.code,
                "node_id": job.node_id,
                "pickup_liters": str(job.pickup_liters),
                "source": getattr(job, "source", "simulated"),
            }
            for job in planning.jobs
        ],
        "vehicles": [
            {
                "code": vehicle.code,
                "vehicle_id": vehicle.spec.vehicle_id,
                "capacity_liters": str(vehicle.spec.capacity_liters),
                "max_reloads": vehicle.spec.max_reloads,
                "shift_limit_minutes": vehicle.spec.shift_limit_minutes,
                "start_depot_id": vehicle.spec.start_depot_id,
                "reload_depot_id": vehicle.spec.reload_depot_id,
                "end_depot_id": vehicle.spec.end_depot_id,
            }
            for vehicle in planning.vehicles
        ],
        "excluded_vehicles": [
            {"code": item.code, "reason": item.reason}
            for item in planning.excluded_vehicles
        ],
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
