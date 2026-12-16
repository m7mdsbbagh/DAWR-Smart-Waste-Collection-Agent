from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from uuid import UUID

from src.collection_policy import (
    CollectionMode,
    CollectionReason,
    ContainerObservation,
    allowed_sources_for_mode,
    evaluate_collection,
)


class CollectionPolicyTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    def observation(self, source="simulated", **changes):
        values = {
            "container_id": UUID(int=1),
            "code": "C001",
            "node_id": "N001",
            "capacity_liters": Decimal("500"),
            "threshold_percent": Decimal("80"),
            "status": "active",
            "node_active": True,
            "fill_percent": Decimal("90"),
            "quality_status": "valid",
            "source": source,
            "measured_at": self.now,
        }
        values.update(changes)
        return ContainerObservation(**values)

    def evaluate(self, source="simulated", mode=CollectionMode.SIMULATION, **changes):
        return evaluate_collection(
            self.observation(source, **changes),
            now=self.now,
            mode=mode,
        )

    def test_simulation_mode_accepts_simulated_source(self):
        result = self.evaluate()
        self.assertTrue(result.eligible)
        self.assertEqual(result.mode, CollectionMode.SIMULATION)

    def test_simulation_mode_rejects_hardware_source_above_threshold(self):
        result = self.evaluate(source="hardware")
        self.assertEqual(result.reason, CollectionReason.SOURCE_NOT_ALLOWED)
        self.assertFalse(result.eligible)
        self.assertEqual(result.estimated_liters, Decimal("450"))

    def test_live_mode_accepts_hardware_source(self):
        result = self.evaluate(source="hardware", mode=CollectionMode.LIVE)
        self.assertTrue(result.eligible)

    def test_live_mode_rejects_simulated_source_above_threshold(self):
        result = self.evaluate(mode=CollectionMode.LIVE)
        self.assertEqual(result.reason, CollectionReason.SOURCE_NOT_ALLOWED)
        self.assertFalse(result.eligible)

    def test_mixed_mode_accepts_both_supported_sources(self):
        for source in ("hardware", "simulated"):
            with self.subTest(source=source):
                self.assertTrue(
                    self.evaluate(source=source, mode=CollectionMode.MIXED).eligible
                )

    def test_below_threshold_source_mismatch_is_not_reported_as_blocker(self):
        result = self.evaluate(
            source="simulated",
            mode=CollectionMode.LIVE,
            fill_percent=Decimal("50"),
        )
        self.assertEqual(result.reason, CollectionReason.BELOW_THRESHOLD)

    def test_missing_or_unknown_source_is_invalid(self):
        for source in (None, "sensor_guess", "HARDWARE"):
            with self.subTest(source=source):
                result = self.evaluate(source=source)
                self.assertEqual(result.reason, CollectionReason.INVALID_SOURCE)

    def test_invalid_mode_fails_closed(self):
        with self.assertRaises(ValueError):
            self.evaluate(mode="automatic")

    def test_mode_allowlists_are_exact(self):
        self.assertEqual(
            allowed_sources_for_mode(CollectionMode.SIMULATION),
            frozenset({"simulated"}),
        )
        self.assertEqual(
            allowed_sources_for_mode(CollectionMode.LIVE),
            frozenset({"hardware"}),
        )
        self.assertEqual(
            allowed_sources_for_mode(CollectionMode.MIXED),
            frozenset({"hardware", "simulated"}),
        )
