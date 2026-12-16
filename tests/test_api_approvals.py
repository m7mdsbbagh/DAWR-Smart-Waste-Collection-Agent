from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.api.app import app
from src.api.routes.approvals import _current_demo_fingerprint
from src.agent_tools import AgentSession
from src.osrm_demo_scenarios import OSRM_DEMO_SCENARIO_ID
from src.plan_draft_store import PlanDraftStore


FINGERPRINT = _current_demo_fingerprint()


def payload(
    plan_id: str = "plan-api-001",
    scenario_id: str = "synthetic_vehicle_failure_demo_v1",
) -> dict:
    return {
        "plan_id": plan_id,
        "scenario_id": scenario_id,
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


class ApprovalApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "api-drafts.sqlite3"
        self.env = patch.dict(os.environ, {
            "DAWR_PLAN_DRAFT_DB": str(self.db_path),
        })
        self.env.start()
        self.client_context = TestClient(
            app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 51000),
        )
        self.client = self.client_context.__enter__()
        self.origin_headers = {"Origin": "http://127.0.0.1", "Sec-Fetch-Site": "same-origin"}
        self.store = app.state.plan_draft_store

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        self.env.stop()
        self.temp_dir.cleanup()

    def create_draft(
        self,
        *,
        fingerprint: str = FINGERPRINT,
        scenario_id: str = "synthetic_vehicle_failure_demo_v1",
        plan_id: str = "plan-api-001",
    ) -> dict:
        return self.store.create_draft(
            payload(plan_id=plan_id, scenario_id=scenario_id),
            snapshot_fingerprint=fingerprint,
        )

    def decision_body(self, draft: dict, **overrides) -> dict:
        body = {
            "decision": "approved",
            "expected_version": draft["version"],
            "expected_snapshot_fingerprint": draft["snapshot_fingerprint"],
        }
        body.update(overrides)
        return body

    def test_empty_queue_is_explicitly_synthetic(self):
        response = self.client.get("/api/v1/approvals")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 0)
        self.assertEqual(response.json()["data_origin"], "synthetic")
        self.assertFalse(response.json()["execution_authorized"])

    def test_pending_draft_is_visible_in_queue(self):
        draft = self.create_draft()
        response = self.client.get("/api/v1/approvals")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        self.assertEqual(response.json()["items"][0]["draft_id"], draft["draft_id"])

    def test_detail_returns_payload_and_audit_history(self):
        draft = self.create_draft()
        response = self.client.get(f"/api/v1/approvals/{draft['draft_id']}")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["draft"]["payload"]["validation"]["valid"])
        self.assertEqual(response.json()["events"][0]["event_type"], "created")
        self.assertFalse(response.json()["dispatch_available"])

    def test_unknown_draft_returns_404(self):
        response = self.client.get("/api/v1/approvals/not-found")
        self.assertEqual(response.status_code, 404)

    def test_decision_without_origin_is_rejected(self):
        draft = self.create_draft()
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            json=self.decision_body(draft),
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "same_origin_required")

    def test_cross_origin_decision_is_rejected(self):
        draft = self.create_draft()
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers={"Origin": "https://attacker.example"},
            json=self.decision_body(draft),
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "same_origin_required")

    def test_cross_site_fetch_metadata_is_rejected(self):
        draft = self.create_draft()
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers={**self.origin_headers, "Sec-Fetch-Site": "cross-site"},
            json=self.decision_body(draft),
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "same_origin_required")

    def test_human_approval_records_state_but_never_authorizes_execution(self):
        draft = self.create_draft()
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=self.decision_body(draft),
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["draft"]["status"], "approved")
        self.assertFalse(body["execution_authorized"])
        self.assertFalse(body["dispatch_available"])
        events = self.store.list_events(draft["draft_id"])
        self.assertEqual([event["event_type"] for event in events], ["created", "approved"])

    def test_rejection_is_also_persisted(self):
        draft = self.create_draft()
        body = self.decision_body(draft, decision="rejected", note="Needs review")
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=body,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["draft"]["status"], "rejected")

    def test_stale_version_returns_409(self):
        draft = self.create_draft()
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=self.decision_body(draft, expected_version=2),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "draft_stale")

    def test_changed_snapshot_returns_409(self):
        draft = self.create_draft(fingerprint="b" * 64)
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=self.decision_body(draft),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "draft_stale")

    def test_second_decision_returns_409(self):
        draft = self.create_draft()
        first = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=self.decision_body(draft),
        )
        self.assertEqual(first.status_code, 200)
        second = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=self.decision_body(draft, expected_version=2),
        )
        self.assertEqual(second.status_code, 409)

    def test_osrm_fixture_draft_can_be_approved_against_its_own_source_snapshot(self):
        session = AgentSession.synthetic_osrm_integration_demo()
        draft = self.create_draft(
            fingerprint=session.source_snapshot_fingerprint(),
            scenario_id=OSRM_DEMO_SCENARIO_ID,
            plan_id="plan-osrm-api-001",
        )
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=self.decision_body(draft),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["draft"]["status"], "approved")
        self.assertFalse(response.json()["execution_authorized"])
        self.assertFalse(response.json()["dispatch_available"])

    def test_unknown_scenario_draft_fails_closed(self):
        draft = self.create_draft(
            scenario_id="unknown_scenario_v99",
            plan_id="plan-unknown-api-001",
        )
        response = self.client.post(
            f"/api/v1/approvals/{draft['draft_id']}/decision",
            headers=self.origin_headers,
            json=self.decision_body(draft),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "draft_conflict")
        self.assertEqual(
            self.store.get_draft(draft["draft_id"])["status"],
            "pending_approval",
        )

    def test_non_loopback_client_is_rejected(self):
        with TestClient(
            app,
            base_url="http://example.test",
            client=("192.0.2.10", 51000),
        ) as remote_client:
            response = remote_client.get("/api/v1/approvals")
        self.assertEqual(response.status_code, 403)

    def test_non_loopback_host_is_rejected_even_for_loopback_client(self):
        with TestClient(
            app,
            base_url="http://attacker.example",
            client=("127.0.0.1", 51001),
        ) as rebound_client:
            response = rebound_client.get("/api/v1/approvals")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "local_access_only")


if __name__ == "__main__":
    unittest.main()
