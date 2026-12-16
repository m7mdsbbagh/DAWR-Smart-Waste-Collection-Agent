from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.api.app import app
from src.fleet_intelligence import build_fleet_snapshot


class FleetOverviewApiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {
            "DAWR_PLAN_DRAFT_DB": os.path.join(cls.temp_dir.name, "drafts.sqlite3"),
        })
        cls.env.start()
        cls.client = TestClient(
            app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 52000),
        )
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        cls.env.stop()
        cls.temp_dir.cleanup()

    @staticmethod
    def row(code, *, status="available", reload_active=True):
        return {
            "code": code,
            "operational_status": status,
            "capacity_liters": "1500.00",
            "max_reloads": 2,
            "shift_limit_minutes": 480,
            "start_depot_node_id": "D-START",
            "reload_depot_node_id": "D-RELOAD",
            "end_depot_node_id": "D-END",
            "start_depot_active": True,
            "reload_depot_active": reload_active,
            "end_depot_active": True,
        }

    def snapshot(self, rows):
        return build_fleet_snapshot(
            rows,
            captured_at=datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc),
            isolation_level="repeatable read",
            read_only=True,
        )

    def test_overview_returns_database_vehicle_readiness_and_capacity_summary(self):
        snapshot = self.snapshot((
            self.row("V001"),
            self.row("V002", status="maintenance"),
            self.row("V003", reload_active=False),
        ))
        with patch("src.api.routes.fleet.capture_fleet_snapshot", return_value=snapshot) as provider:
            response = self.client.get("/api/v1/fleet/overview")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["data_origin"], "database")
        self.assertEqual(payload["isolation_level"], "repeatable read")
        self.assertTrue(payload["read_only"])
        self.assertEqual(payload["summary"]["total_vehicles"], 3)
        self.assertEqual(payload["summary"]["eligible_vehicles"], 1)
        self.assertEqual(payload["summary"]["excluded_vehicles"], 2)
        self.assertEqual(payload["summary"]["registered_capacity_liters"], "4500.00")
        self.assertEqual(payload["summary"]["eligible_one_trip_capacity_liters"], "1500.00")
        self.assertTrue(payload["items"][0]["eligible_for_planning"])
        self.assertEqual(payload["items"][1]["exclusion_reason"], "vehicle_maintenance")
        self.assertEqual(payload["items"][2]["exclusion_reason"], "reload_depot_inactive")
        provider.assert_called_once()

    def test_empty_fleet_is_a_valid_empty_state(self):
        with patch(
            "src.api.routes.fleet.capture_fleet_snapshot",
            return_value=self.snapshot(()),
        ):
            response = self.client.get("/api/v1/fleet/overview")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])
        self.assertEqual(response.json()["summary"]["total_vehicles"], 0)

    def test_database_failure_is_sanitized_as_503(self):
        with patch(
            "src.api.routes.fleet.capture_fleet_snapshot",
            side_effect=RuntimeError("postgres://private-user:secret@host/db"),
        ):
            response = self.client.get("/api/v1/fleet/overview")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "fleet_data_unavailable")
        self.assertNotIn("secret", response.text)
        self.assertNotIn("private-user", response.text)

    def test_non_loopback_client_is_rejected_before_database_access(self):
        with patch("src.api.routes.fleet.capture_fleet_snapshot") as provider:
            with TestClient(
                app,
                base_url="http://127.0.0.1",
                client=("192.0.2.10", 52001),
            ) as remote_client:
                response = remote_client.get("/api/v1/fleet/overview")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "local_access_only")
        provider.assert_not_called()
