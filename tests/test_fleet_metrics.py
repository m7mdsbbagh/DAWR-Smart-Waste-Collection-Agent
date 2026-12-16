from decimal import Decimal
import unittest

from src.fleet_metrics import summarize_fleet_durations


class FleetDurationMetricsTests(unittest.TestCase):
    def test_sum_and_makespan_are_distinct_for_parallel_routes(self):
        metrics = summarize_fleet_durations([54.15, 132.45])
        self.assertEqual(metrics.total_vehicle_minutes, 186.6)
        self.assertEqual(metrics.fleet_makespan_minutes, 132.45)
        self.assertEqual(metrics.route_count, 2)

    def test_empty_fleet_has_zero_metrics(self):
        metrics = summarize_fleet_durations([])
        self.assertEqual(metrics.total_vehicle_minutes, 0.0)
        self.assertEqual(metrics.fleet_makespan_minutes, 0.0)
        self.assertEqual(metrics.route_count, 0)

    def test_decimal_inputs_preserve_exact_sum_before_reporting(self):
        metrics = summarize_fleet_durations(
            [Decimal("0.1"), Decimal("0.2")]
        )
        self.assertAlmostEqual(metrics.total_vehicle_minutes, 0.3)
        self.assertEqual(metrics.fleet_makespan_minutes, 0.2)

    def test_negative_nonfinite_and_boolean_values_are_rejected(self):
        for invalid in (-1, float("nan"), float("inf"), True):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    summarize_fleet_durations([invalid])

    def test_non_numeric_input_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize_fleet_durations(["12"])
