from decimal import Decimal
import unittest

from src.duration_policy import (
    minutes_to_seconds_ceil,
    seconds_to_minutes,
    seconds_delta_to_minutes,
    shift_limit_minutes_to_seconds,
)


class DurationPolicyTests(unittest.TestCase):
    def test_travel_components_are_ceiled_independently(self):
        route_a_seconds = [59.9, 59.9, 59.9]
        route_b_seconds = [58.1, 58.1, 63.3]

        route_a = sum(
            minutes_to_seconds_ceil(value / 60)
            for value in route_a_seconds
        )
        route_b = sum(
            minutes_to_seconds_ceil(value / 60)
            for value in route_b_seconds
        )

        self.assertEqual(route_a, 180)
        self.assertEqual(route_b, 182)

    def test_decimal_values_avoid_binary_float_rounding(self):
        just_below_one_second = Decimal(
            "0.0166666666666666666666666666"
        )
        self.assertEqual(
            minutes_to_seconds_ceil(just_below_one_second),
            1,
        )

    def test_shift_limit_is_floored_not_extended(self):
        limit_minutes = Decimal("1.0001") / Decimal("60")
        self.assertEqual(
            shift_limit_minutes_to_seconds(limit_minutes),
            1,
        )
        self.assertEqual(shift_limit_minutes_to_seconds(23), 1380)

    def test_invalid_duration_values_are_rejected(self):
        for value in (True, float("nan"), float("inf"), -0.1, "5", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    minutes_to_seconds_ceil(value)

    def test_seconds_are_reported_in_minutes_without_rounding(self):
        self.assertEqual(seconds_to_minutes(1382), 1382 / 60)
        with self.assertRaises(ValueError):
            seconds_to_minutes(-1)

    def test_signed_solver_delta_supports_both_directions(self):
        self.assertEqual(seconds_delta_to_minutes(90), 1.5)
        self.assertEqual(seconds_delta_to_minutes(-90), -1.5)
        self.assertEqual(seconds_delta_to_minutes(0), 0.0)
        for value in (True, 1.5, "90"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    seconds_delta_to_minutes(value)


if __name__ == "__main__":
    unittest.main()
