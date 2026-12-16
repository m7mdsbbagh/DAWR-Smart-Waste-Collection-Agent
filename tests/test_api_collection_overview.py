from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient

from src.api.app import app
from src.collection_policy import (
    CollectionDecision,
    CollectionMode,
    CollectionReason,
    ContainerObservation,
)


class CollectionOverviewApiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(
            os.environ,
        )
        cls.env.start()
        cls.client = TestClient(
            app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 51000),
        )
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        cls.env.stop()

    def observation(
        self,
        code: str,
        *,
        fill: str,
        capacity: str = "200",
        source: str = "simulated",
    ):
        return ContainerObservation(
            container_id=UUID(int=sum(ord(char) for char in code)),
            code=code,
            node_id=f"NODE-{code}",
            capacity_liters=Decimal(capacity),
            threshold_percent=Decimal("80"),
            status="active",
            node_active=True,
            fill_percent=Decimal(fill),
            quality_status="valid",
            source=source,
            measured_at=datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc),
        )

    def test_overview_returns_database_decisions_and_exact_decimal_summary(self):
        eligible_observation = self.observation("C-01", fill="90")
        below_threshold_observation = self.observation("C-02", fill="50")
        hardware_observation = self.observation(
            "C-03", fill="95", source="hardware"
        )
        decisions = (
            CollectionDecision(
                observation=eligible_observation,
                reason=CollectionReason.COLLECTION_REQUIRED,
                mode=CollectionMode.SIMULATION,
                estimated_liters=Decimal("180.00"),
            ),
            CollectionDecision(
                observation=below_threshold_observation,
                reason=CollectionReason.BELOW_THRESHOLD,
                mode=CollectionMode.SIMULATION,
                estimated_liters=Decimal("100.00"),
            ),
            CollectionDecision(
                observation=hardware_observation,
                reason=CollectionReason.SOURCE_NOT_ALLOWED,
                mode=CollectionMode.SIMULATION,
                estimated_liters=Decimal("190.00"),
            ),
        )

        with patch(
            "src.api.routes.collection.get_collection_decisions",
            return_value=decisions,
        ) as provider:
            response = self.client.get("/api/v1/collection/overview")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["data_origin"], "database")
        self.assertEqual(payload["mode"], "simulation")
        self.assertEqual(payload["summary"]["total_containers"], 3)
        self.assertEqual(payload["summary"]["eligible_containers"], 1)
        self.assertEqual(payload["summary"]["excluded_containers"], 2)
        self.assertEqual(
            Decimal(payload["summary"]["estimated_collection_liters"]),
            Decimal("180.00"),
        )
        self.assertEqual(payload["items"][0]["container_code"], "C-01")
        self.assertTrue(payload["items"][0]["eligible"])
        self.assertEqual(payload["items"][1]["reason"], "below_threshold")
        self.assertEqual(payload["items"][2]["source"], "hardware")
        self.assertEqual(payload["items"][2]["reason"], "source_not_allowed")
        provider.assert_called_once()
        self.assertEqual(provider.call_args.kwargs["mode"], CollectionMode.SIMULATION)
        self.assertIsNotNone(provider.call_args.kwargs["now"].utcoffset())

    def test_explicit_collection_mode_is_forwarded(self):
        with patch(
            "src.api.routes.collection.get_collection_decisions",
            return_value=(),
        ) as provider:
            response = self.client.get(
                "/api/v1/collection/overview?mode=mixed"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mode"], "mixed")
        self.assertEqual(provider.call_args.kwargs["mode"], CollectionMode.MIXED)

    def test_empty_database_result_is_a_valid_empty_state(self):
        with patch(
            "src.api.routes.collection.get_collection_decisions",
            return_value=(),
        ):
            response = self.client.get("/api/v1/collection/overview")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])
        self.assertEqual(response.json()["summary"]["total_containers"], 0)

    def test_database_configuration_failure_is_sanitized_as_503(self):
        with patch(
            "src.api.routes.collection.get_collection_decisions",
            side_effect=RuntimeError("Missing environment variable: DB_APP_PASSWORD=secret"),
        ):
            response = self.client.get("/api/v1/collection/overview")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"]["code"],
            "collection_data_unavailable",
        )
        self.assertNotIn("secret", response.text)
        self.assertNotIn("DB_APP_PASSWORD", response.text)

    def test_missing_database_driver_is_sanitized_as_503(self):
        with patch(
            "src.api.routes.collection.get_collection_decisions",
            side_effect=ModuleNotFoundError("No module named psycopg"),
        ):
            response = self.client.get("/api/v1/collection/overview")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"]["code"],
            "collection_data_unavailable",
        )
        self.assertNotIn("psycopg", response.text)

    def test_database_query_failure_is_sanitized_as_503(self):
        from sqlalchemy.exc import SQLAlchemyError

        with patch(
            "src.api.routes.collection.get_collection_decisions",
            side_effect=SQLAlchemyError("connection string contains sensitive detail"),
        ):
            response = self.client.get("/api/v1/collection/overview")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"]["code"],
            "collection_data_unavailable",
        )
        self.assertNotIn("sensitive detail", response.text)

    def test_invalid_mode_is_rejected_before_database_access(self):
        with patch(
            "src.api.routes.collection.get_collection_decisions"
        ) as provider:
            response = self.client.get(
                "/api/v1/collection/overview?mode=automatic"
            )

        self.assertEqual(response.status_code, 422)
        provider.assert_not_called()

    def test_liveness_does_not_claim_database_readiness(self):
        response = self.client.get("/api/v1/health/live")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertNotIn("database", response.json())

    def test_collection_overview_rejects_non_loopback_clients(self):
        with patch(
            "src.api.routes.collection.get_collection_decisions"
        ) as provider:
            with TestClient(
                app,
                base_url="http://example.test",
                client=("192.0.2.10", 51000),
            ) as remote_client:
                response = remote_client.get("/api/v1/collection/overview")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "local_access_only")
        provider.assert_not_called()

    def test_frontend_shell_is_served_by_same_origin_api(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("DAWR", response.text)
        self.assertIn('data-page-view="overview"', response.text)
