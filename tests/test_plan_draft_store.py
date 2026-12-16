from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.plan_draft_store import (
    DraftConflictError,
    DraftNotFoundError,
    PlanDraftStore,
    StaleDraftError,
    planning_snapshot_fingerprint,
)


FINGERPRINT = "a" * 64


def valid_payload(plan_id: str = "plan-001") -> dict:
    return {
        "plan_id": plan_id,
        "plan_kind": "recovery",
        "status": "validated_plan",
        "valid": True,
        "solver": "exact_reference",
        "data_provenance": "synthetic",
        "collection_mode": "simulation",
        "simulation": True,
        "execution_authorized": False,
        "validation": {"valid": True, "errors": []},
        "routes": [],
    }


class PlanDraftStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "drafts.sqlite3"
        self.store = PlanDraftStore(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def create(self, payload: dict | None = None) -> dict:
        return self.store.create_draft(
            payload or valid_payload(),
            snapshot_fingerprint=FINGERPRINT,
        )

    def test_creates_pending_draft_and_creation_audit(self):
        draft = self.create()
        self.assertEqual(draft["status"], "pending_approval")
        self.assertEqual(draft["version"], 1)
        self.assertFalse(draft["execution_authorized"])
        self.assertEqual(draft["approval_scope"], "synthetic_demo_draft_only")
        self.assertEqual(draft["payload"]["plan_id"], "plan-001")
        events = self.store.list_events(draft["draft_id"])
        self.assertEqual([event["event_type"] for event in events], ["created"])

    def test_same_plan_is_idempotent(self):
        first = self.create()
        second = self.create()
        self.assertEqual(first["draft_id"], second["draft_id"])
        self.assertEqual(len(self.store.list_drafts()), 1)
        self.assertEqual(len(self.store.list_events(first["draft_id"])), 1)

    def test_same_plan_id_with_changed_content_is_rejected(self):
        self.create()
        changed = valid_payload()
        changed["routes"] = [{"vehicle_code": "V001"}]
        with self.assertRaises(DraftConflictError):
            self.create(changed)

    def test_rejects_unvalidated_plan(self):
        payload = valid_payload()
        payload["valid"] = False
        with self.assertRaises(DraftConflictError):
            self.create(payload)

    def test_rejects_missing_independent_validation(self):
        payload = valid_payload()
        payload["validation"]["valid"] = False
        with self.assertRaises(DraftConflictError):
            self.create(payload)

    def test_rejects_live_or_non_synthetic_plan(self):
        payload = valid_payload()
        payload["simulation"] = False
        payload["data_provenance"] = "database_hardware_labeled"
        payload["collection_mode"] = "live"
        with self.assertRaises(DraftConflictError):
            self.create(payload)

    def test_rejects_execution_authority(self):
        payload = valid_payload()
        payload["execution_authorized"] = True
        with self.assertRaises(DraftConflictError):
            self.create(payload)

    def test_approval_updates_status_version_and_audit(self):
        draft = self.create()
        approved = self.store.decide_draft(
            draft["draft_id"],
            "approved",
            expected_version=1,
            expected_snapshot_fingerprint=FINGERPRINT,
            current_snapshot_fingerprint=FINGERPRINT,
            actor="local_supervisor",
        )
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["version"], 2)
        self.assertFalse(approved["execution_authorized"])
        events = self.store.list_events(draft["draft_id"])
        self.assertEqual([event["event_type"] for event in events], ["created", "approved"])
        self.assertEqual(events[-1]["actor"], "local_supervisor")

    def test_rejection_is_a_persistent_human_decision(self):
        draft = self.create()
        rejected = self.store.decide_draft(
            draft["draft_id"],
            "rejected",
            expected_version=1,
            expected_snapshot_fingerprint=FINGERPRINT,
            current_snapshot_fingerprint=FINGERPRINT,
            actor="local_supervisor",
            note="Capacity review required",
        )
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["decision_note"], "Capacity review required")

    def test_stale_version_is_rejected(self):
        draft = self.create()
        with self.assertRaises(StaleDraftError):
            self.store.decide_draft(
                draft["draft_id"],
                "approved",
                expected_version=2,
                expected_snapshot_fingerprint=FINGERPRINT,
                current_snapshot_fingerprint=FINGERPRINT,
                actor="local_supervisor",
            )

    def test_changed_snapshot_is_rejected(self):
        draft = self.create()
        with self.assertRaises(StaleDraftError):
            self.store.decide_draft(
                draft["draft_id"],
                "approved",
                expected_version=1,
                expected_snapshot_fingerprint=FINGERPRINT,
                current_snapshot_fingerprint="b" * 64,
                actor="local_supervisor",
            )

    def test_second_decision_is_rejected(self):
        draft = self.create()
        self.store.decide_draft(
            draft["draft_id"],
            "approved",
            expected_version=1,
            expected_snapshot_fingerprint=FINGERPRINT,
            current_snapshot_fingerprint=FINGERPRINT,
            actor="local_supervisor",
        )
        with self.assertRaises(DraftConflictError):
            self.store.decide_draft(
                draft["draft_id"],
                "rejected",
                expected_version=2,
                expected_snapshot_fingerprint=FINGERPRINT,
                current_snapshot_fingerprint=FINGERPRINT,
                actor="local_supervisor",
            )

    def test_missing_draft_is_reported(self):
        with self.assertRaises(DraftNotFoundError):
            self.store.get_draft("missing")

    def test_list_can_filter_pending(self):
        self.create(valid_payload("plan-001"))
        self.create(valid_payload("plan-002"))
        self.assertEqual(len(self.store.list_drafts(status="pending_approval")), 2)

    def test_invalid_fingerprint_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.create_draft(valid_payload(), snapshot_fingerprint="not-a-hash")

    def test_creates_parent_directory(self):
        nested = Path(self.temp_dir.name) / "new" / "nested" / "drafts.sqlite3"
        store = PlanDraftStore(nested)
        self.assertTrue(nested.exists())
        self.assertEqual(store.list_drafts(), [])


if __name__ == "__main__":
    unittest.main()
