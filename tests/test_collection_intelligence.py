
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import UUID

from src.collection_intelligence import (
    CollectionReason,
    ContainerObservation,
    evaluate_collection,
)


class CollectionIntelligenceTests(TestCase):

    def setUp(self):

        self.now = datetime(
            2026, 1, 1, 12, 0,
            tzinfo=timezone.utc,
        )

        self.observation = ContainerObservation(
            container_id=UUID(int=1),
            code="TEST-C001",
            node_id="TEST-N001",
            capacity_liters=Decimal("300"),
            threshold_percent=Decimal("80"),
            status="active",
            node_active=True,
            fill_percent=Decimal("90"),
            quality_status="valid",
            source="simulated",
            measured_at=self.now,
        )

    def evaluate(self, **changes):

        observation = replace(
            self.observation,
            **changes,
        )

        return evaluate_collection(
            observation,
            now=self.now,
        )

    def test_collection_required(self):

        result = self.evaluate()

        self.assertTrue(result.eligible)

        self.assertEqual(
            result.estimated_liters,
            Decimal("270"),
        )

    def test_exact_threshold_is_eligible(self):

        result = self.evaluate(
            fill_percent=Decimal("80")
        )

        self.assertTrue(result.eligible)

    def test_below_threshold(self):

        result = self.evaluate(
            fill_percent=Decimal("79")
        )

        self.assertFalse(result.eligible)

        self.assertEqual(
            result.reason,
            CollectionReason.BELOW_THRESHOLD,
        )

    def test_missing_reading(self):

        result = self.evaluate(
            measured_at=None,
            fill_percent=None,
            quality_status=None,
        )

        self.assertEqual(
            result.reason,
            CollectionReason.NO_READING,
        )

    def test_invalid_quality(self):

        for status in ("suspect", "invalid"):

            with self.subTest(status=status):

                result = self.evaluate(
                    quality_status=status
                )

                self.assertEqual(
                    result.reason,
                    CollectionReason.UNRELIABLE_READING,
                )

    def test_stale_reading(self):

        result = self.evaluate(
            measured_at=self.now - timedelta(hours=25)
        )

        self.assertEqual(
            result.reason,
            CollectionReason.STALE_READING,
        )

    def test_reading_age_boundary(self):

        result = self.evaluate(
            measured_at=self.now - timedelta(hours=24)
        )

        self.assertTrue(result.eligible)

    def test_future_reading(self):

        result = self.evaluate(
            measured_at=self.now + timedelta(minutes=5)
        )

        self.assertEqual(
            result.reason,
            CollectionReason.FUTURE_READING,
        )

    def test_unavailable_container(self):

        for status in ("inactive", "maintenance"):

            with self.subTest(status=status):

                result = self.evaluate(status=status)

                self.assertEqual(
                    result.reason,
                    CollectionReason.CONTAINER_UNAVAILABLE,
                )

    def test_inactive_node(self):

        result = self.evaluate(node_active=False)

        self.assertEqual(
            result.reason,
            CollectionReason.NODE_INACTIVE,
        )

    def test_invalid_fill_percent(self):

        for value in ("-1", "101", "NaN", "Infinity"):

            with self.subTest(value=value):

                result = self.evaluate(
                    fill_percent=Decimal(value)
                )

                self.assertEqual(
                    result.reason,
                    CollectionReason.INVALID_DATA,
                )

    def test_invalid_capacity(self):

        result = self.evaluate(
            capacity_liters=Decimal("0")
        )

        self.assertEqual(
            result.reason,
            CollectionReason.INVALID_DATA,
        )

    def test_import_does_not_load_database_stack(self):
        project_root = Path(__file__).resolve().parents[1]
        code = (
            "import sys; import src.collection_intelligence; "
            "assert 'src.database' not in sys.modules; "
            "assert 'src.models' not in sys.modules; "
            "assert 'sqlalchemy' not in sys.modules"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=project_root,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

