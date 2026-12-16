import unittest
from dataclasses import replace
from decimal import Decimal
from math import inf, isfinite, nan

from src.dawr_domain import (
    RoutePlan,
    RouteStop,
    TravelCost,
    VehicleSpec,
    validate_collection_plan,
    validate_route,
)


class MultiTripValidationTests(unittest.TestCase):
    def setUp(self):
        self.vehicle = VehicleSpec(
            vehicle_id="TRUCK-01",
            capacity_liters=600,
            max_reloads=1,
            shift_limit_minutes=120,
            start_depot_id="START",
            reload_depot_id="UNLOAD",
            end_depot_id="END",
        )

        self.stops = [
            RouteStop(kind="start", node_id="START"),
            RouteStop(kind="pickup", node_id="A", container_id="BIN-A", pickup_liters=350, service_minutes=5),
            RouteStop(kind="pickup", node_id="B", container_id="BIN-B", pickup_liters=200, service_minutes=5),
            RouteStop(kind="unload", node_id="UNLOAD", service_minutes=15, continue_after_unload=True),
            RouteStop(kind="pickup", node_id="C", container_id="BIN-C", pickup_liters=250, service_minutes=5),
            RouteStop(kind="pickup", node_id="D", container_id="BIN-D", pickup_liters=200, service_minutes=5),
            RouteStop(kind="unload", node_id="UNLOAD", service_minutes=15, continue_after_unload=False),
            RouteStop(kind="end", node_id="END"),
        ]

        self.travel_costs = {
            ("START", "A"): TravelCost(2.0, 5),
            ("A", "B"): TravelCost(1.5, 4),
            ("B", "UNLOAD"): TravelCost(3.0, 8),
            ("UNLOAD", "C"): TravelCost(2.0, 6),
            ("C", "D"): TravelCost(1.0, 3),
            ("D", "UNLOAD"): TravelCost(2.5, 7),
            ("UNLOAD", "END"): TravelCost(1.5, 4),
        }

    def test_valid_two_trip_collection_plan(self):
        result = validate_route(
            RoutePlan("TRUCK-01", self.stops),
            self.vehicle,
            self.travel_costs,
        )
        self.assertTrue(result.valid, result.errors)
        self.assertEqual(result.trip_count, 2)
        self.assertEqual(result.reload_count, 1)
        self.assertEqual(result.duration_minutes, 87)
        self.assertAlmostEqual(result.distance_km, 13.5)
        self.assertEqual(result.max_load_liters, 550)
        self.assertEqual(len(result.served_container_ids), 4)

    def test_shift_feasibility_uses_per_leg_second_ceiling(self):
        vehicle = replace(
            self.vehicle,
            max_reloads=0,
            shift_limit_minutes=23,
        )
        stops = (
            RouteStop(kind="start", node_id="START"),
            RouteStop(
                kind="pickup",
                node_id="A",
                container_id="BIN-A",
                pickup_liters=100,
                service_minutes=5,
            ),
            RouteStop(
                kind="pickup",
                node_id="B",
                container_id="BIN-B",
                pickup_liters=100,
                service_minutes=5,
            ),
            RouteStop(
                kind="unload",
                node_id="UNLOAD",
                service_minutes=10,
                continue_after_unload=False,
            ),
            RouteStop(kind="end", node_id="END"),
        )
        # The unrounded sum is 22:59.5, which previously passed a 23-minute
        # limit. Canonical per-edge ceiling is 1,382 s + 1,200 s service.
        costs = {
            ("START", "A"): TravelCost(1.0, 58.1 / 60),
            ("A", "B"): TravelCost(1.0, 58.1 / 60),
            ("B", "UNLOAD"): TravelCost(1.0, 63.3 / 60),
            ("UNLOAD", "END"): TravelCost(0.0, 0.0),
        }

        result = validate_route(
            RoutePlan("TRUCK-01", stops),
            vehicle,
            costs,
        )

        self.assertFalse(result.valid)
        self.assertEqual(result.duration_seconds, 1382)
        self.assertAlmostEqual(result.duration_minutes, 1382 / 60)
        self.assertTrue(
            any("Shift limit exceeded" in error for error in result.errors)
        )

    def test_decimal_pickups_equal_to_capacity_are_accepted(self):
        vehicle = replace(
            self.vehicle,
            capacity_liters=Decimal("600.00"),
            max_reloads=0,
        )
        stops = (
            RouteStop(kind="start", node_id="START"),
            RouteStop(
                kind="pickup", node_id="A", container_id="C1",
                pickup_liters=Decimal("212.44"),
            ),
            RouteStop(
                kind="pickup", node_id="B", container_id="C2",
                pickup_liters=Decimal("320.22"),
            ),
            RouteStop(
                kind="pickup", node_id="C", container_id="C3",
                pickup_liters=Decimal("67.34"),
            ),
            RouteStop(
                kind="unload", node_id="UNLOAD",
                continue_after_unload=False,
            ),
            RouteStop(kind="end", node_id="END"),
        )
        nodes = ("START", "A", "B", "C", "UNLOAD", "END")
        costs = {
            (origin, destination): TravelCost(
                0.0 if origin == destination else 1.0,
                0.0 if origin == destination else 1.0,
            )
            for origin in nodes
            for destination in nodes
        }

        result = validate_route(
            RoutePlan("TRUCK-01", stops),
            vehicle,
            costs,
        )

        self.assertTrue(result.valid, result.errors)
        self.assertEqual(result.max_load_liters, 600.0)

    def test_decimal_capacity_overage_below_one_milliliter_is_rejected(self):
        vehicle = replace(
            self.vehicle,
            capacity_liters=Decimal("600.00"),
            max_reloads=0,
        )
        stops = (
            RouteStop(kind="start", node_id="START"),
            RouteStop(
                kind="pickup", node_id="A", container_id="C1",
                pickup_liters=Decimal("212.44"),
            ),
            RouteStop(
                kind="pickup", node_id="B", container_id="C2",
                pickup_liters=Decimal("320.22"),
            ),
            RouteStop(
                kind="pickup", node_id="C", container_id="C3",
                pickup_liters=Decimal("67.340001"),
            ),
            RouteStop(
                kind="unload", node_id="UNLOAD",
                continue_after_unload=False,
            ),
            RouteStop(kind="end", node_id="END"),
        )
        nodes = ("START", "A", "B", "C", "UNLOAD", "END")
        costs = {
            (origin, destination): TravelCost(
                0.0 if origin == destination else 1.0,
                0.0 if origin == destination else 1.0,
            )
            for origin in nodes
            for destination in nodes
        }

        result = validate_route(
            RoutePlan("TRUCK-01", stops),
            vehicle,
            costs,
        )

        self.assertFalse(result.valid)
        self.assertTrue(
            any("600.000001 L > 600.00 L" in error for error in result.errors),
            result.errors,
        )

    def test_decimal_accumulation_precision_scales_with_input_magnitude(self):
        vehicle = replace(
            self.vehicle,
            capacity_liters=Decimal("1000000000000000000000000000000"),
            max_reloads=0,
        )
        stops = (
            RouteStop(kind="start", node_id="START"),
            RouteStop(
                kind="pickup", node_id="A", container_id="C1",
                pickup_liters=Decimal("1000000000000000000000000000000"),
            ),
            RouteStop(
                kind="pickup", node_id="B", container_id="C2",
                pickup_liters=Decimal("0.01"),
            ),
            RouteStop(
                kind="unload", node_id="UNLOAD",
                continue_after_unload=False,
            ),
            RouteStop(kind="end", node_id="END"),
        )
        nodes = ("START", "A", "B", "UNLOAD", "END")
        costs = {
            (origin, destination): TravelCost(
                0.0 if origin == destination else 1.0,
                0.0 if origin == destination else 1.0,
            )
            for origin in nodes
            for destination in nodes
        }

        result = validate_route(
            RoutePlan("TRUCK-01", stops),
            vehicle,
            costs,
        )

        self.assertFalse(result.valid)
        self.assertTrue(
            any("Capacity exceeded" in error for error in result.errors),
            result.errors,
        )

    def test_float_volume_inputs_use_decimal_string_semantics(self):
        stops = (
            RouteStop(kind="start", node_id="START"),
            RouteStop(
                kind="pickup", node_id="A", container_id="C1",
                pickup_liters=212.44,
            ),
            RouteStop(
                kind="pickup", node_id="B", container_id="C2",
                pickup_liters=320.22,
            ),
            RouteStop(
                kind="pickup", node_id="C", container_id="C3",
                pickup_liters=67.34,
            ),
            RouteStop(
                kind="unload", node_id="UNLOAD",
                continue_after_unload=False,
            ),
            RouteStop(kind="end", node_id="END"),
        )
        nodes = ("START", "A", "B", "C", "UNLOAD", "END")
        costs = {
            (origin, destination): TravelCost(
                0.0 if origin == destination else 1.0,
                0.0 if origin == destination else 1.0,
            )
            for origin in nodes
            for destination in nodes
        }

        result = validate_route(
            RoutePlan("TRUCK-01", stops),
            replace(self.vehicle, max_reloads=0),
            costs,
        )

        self.assertTrue(result.valid, result.errors)

    def test_capacity_overflow_is_rejected(self):
        stops = list(self.stops)
        stops[2] = RouteStop(
            kind="pickup",
            node_id="B",
            container_id="BIN-B",
            pickup_liters=300,
            service_minutes=5,
        )
        result = validate_route(RoutePlan("TRUCK-01", stops), self.vehicle, self.travel_costs)
        self.assertFalse(result.valid)
        self.assertTrue(any("Capacity exceeded" in error for error in result.errors))

    def test_non_integer_reload_limits_are_rejected(self):
        for invalid_value in (1.5, 1.0, True, "1"):
            with self.subTest(value=invalid_value):
                vehicle = replace(
                    self.vehicle,
                    max_reloads=invalid_value,
                )
                result = validate_route(
                    RoutePlan("TRUCK-01", self.stops),
                    vehicle,
                    self.travel_costs,
                )
                self.assertFalse(result.valid)
                self.assertIn(
                    "max_reloads must be an integer.",
                    result.errors,
                )

    def test_reload_limit_is_enforced(self):
        vehicle = VehicleSpec(
            vehicle_id="TRUCK-01",
            capacity_liters=600,
            max_reloads=0,
            shift_limit_minutes=120,
            start_depot_id="START",
            reload_depot_id="UNLOAD",
            end_depot_id="END",
        )
        result = validate_route(RoutePlan("TRUCK-01", self.stops), vehicle, self.travel_costs)
        self.assertFalse(result.valid)
        self.assertTrue(any("Reload limit exceeded" in error for error in result.errors))

    def test_unloading_time_counts_toward_shift(self):
        vehicle = VehicleSpec(
            vehicle_id="TRUCK-01",
            capacity_liters=600,
            max_reloads=1,
            shift_limit_minutes=80,
            start_depot_id="START",
            reload_depot_id="UNLOAD",
            end_depot_id="END",
        )
        result = validate_route(RoutePlan("TRUCK-01", self.stops), vehicle, self.travel_costs)
        self.assertFalse(result.valid)
        self.assertTrue(any("Shift limit exceeded" in error for error in result.errors))

    def test_collection_coverage_is_checked(self):
        ok, errors, _ = validate_collection_plan(
            [RoutePlan("TRUCK-01", self.stops)],
            {"TRUCK-01": self.vehicle},
            self.travel_costs,
            {"BIN-A", "BIN-B", "BIN-C", "BIN-D", "BIN-E"},
        )
        self.assertFalse(ok)
        self.assertTrue(any("BIN-E" in error for error in errors))

    def test_missing_road_leg_is_rejected(self):
        travel = dict(self.travel_costs)
        del travel[("UNLOAD", "C")]
        result = validate_route(RoutePlan("TRUCK-01", self.stops), self.vehicle, travel)
        self.assertFalse(result.valid)
        self.assertTrue(any("Missing travel cost" in error for error in result.errors))

    def test_non_finite_travel_costs_are_rejected(self):
        for invalid_value in (nan, inf):
            with self.subTest(component="distance", value=invalid_value):
                travel = dict(self.travel_costs)
                travel[("START", "A")] = TravelCost(invalid_value, 5.0)

                result = validate_route(
                    RoutePlan("TRUCK-01", self.stops),
                    self.vehicle,
                    travel,
                )

                self.assertFalse(result.valid)
                self.assertTrue(
                    any("Travel distance" in error and "finite" in error
                        for error in result.errors)
                )
                self.assertTrue(isfinite(result.distance_km))

            with self.subTest(component="duration", value=invalid_value):
                travel = dict(self.travel_costs)
                travel[("START", "A")] = TravelCost(2.0, invalid_value)

                result = validate_route(
                    RoutePlan("TRUCK-01", self.stops),
                    self.vehicle,
                    travel,
                )

                self.assertFalse(result.valid)
                self.assertTrue(
                    any("Travel duration" in error and "finite" in error
                        for error in result.errors)
                )
                self.assertTrue(isfinite(result.duration_minutes))

    def test_non_finite_vehicle_limits_are_rejected(self):
        cases = (
            ("capacity_liters", "Vehicle capacity must be finite."),
            ("max_reloads", "max_reloads must be finite."),
            ("shift_limit_minutes", "Shift limit must be finite."),
        )

        for field_name, expected_error in cases:
            for invalid_value in (nan, inf):
                with self.subTest(field=field_name, value=invalid_value):
                    vehicle = replace(
                        self.vehicle,
                        **{field_name: invalid_value},
                    )
                    result = validate_route(
                        RoutePlan("TRUCK-01", self.stops),
                        vehicle,
                        self.travel_costs,
                    )

                    self.assertFalse(result.valid)
                    self.assertIn(expected_error, result.errors)

    def test_non_finite_decimal_volumes_are_rejected(self):
        for invalid_value in (Decimal("NaN"), Decimal("Infinity")):
            with self.subTest(component="capacity_liters", value=invalid_value):
                vehicle = replace(
                    self.vehicle,
                    capacity_liters=invalid_value,
                )
                result = validate_route(
                    RoutePlan("TRUCK-01", self.stops),
                    vehicle,
                    self.travel_costs,
                )
                self.assertFalse(result.valid)
                self.assertIn("Vehicle capacity must be finite.", result.errors)

            with self.subTest(component="pickup_liters", value=invalid_value):
                stops = list(self.stops)
                stops[1] = replace(
                    stops[1],
                    pickup_liters=invalid_value,
                )
                result = validate_route(
                    RoutePlan("TRUCK-01", stops),
                    self.vehicle,
                    self.travel_costs,
                )
                self.assertFalse(result.valid)
                self.assertTrue(
                    any("pickup volume must be finite" in error for error in result.errors),
                    result.errors,
                )

    def test_non_finite_stop_values_are_rejected(self):
        for invalid_value in (nan, inf):
            with self.subTest(component="service_minutes", value=invalid_value):
                stops = list(self.stops)
                stops[1] = replace(stops[1], service_minutes=invalid_value)

                result = validate_route(
                    RoutePlan("TRUCK-01", stops),
                    self.vehicle,
                    self.travel_costs,
                )

                self.assertFalse(result.valid)
                self.assertTrue(
                    any("service duration must be finite" in error
                        for error in result.errors)
                )
                self.assertTrue(isfinite(result.duration_minutes))

            with self.subTest(component="pickup_liters", value=invalid_value):
                stops = list(self.stops)
                stops[1] = replace(stops[1], pickup_liters=invalid_value)

                result = validate_route(
                    RoutePlan("TRUCK-01", stops),
                    self.vehicle,
                    self.travel_costs,
                )

                self.assertFalse(result.valid)
                self.assertTrue(
                    any("pickup volume must be finite" in error
                        for error in result.errors)
                )
                self.assertTrue(isfinite(result.max_load_liters))

    def test_non_finite_accumulated_distance_is_rejected(self):
        travel = {
            key: TravelCost(1e308, cost.duration_minutes)
            for key, cost in self.travel_costs.items()
        }

        result = validate_route(
            RoutePlan("TRUCK-01", self.stops),
            self.vehicle,
            travel,
        )

        self.assertFalse(result.valid)
        self.assertTrue(
            any("Accumulated route distance is not finite" in error
                for error in result.errors)
        )
        self.assertTrue(isfinite(result.distance_km))

    def test_non_finite_accumulated_duration_is_rejected(self):
        vehicle = replace(self.vehicle, shift_limit_minutes=1e308)
        travel = {
            key: TravelCost(cost.distance_km, 1e308)
            for key, cost in self.travel_costs.items()
        }

        result = validate_route(
            RoutePlan("TRUCK-01", self.stops),
            vehicle,
            travel,
        )

        self.assertFalse(result.valid)
        self.assertTrue(
            any("Accumulated route duration is not finite" in error
                for error in result.errors)
        )
        self.assertTrue(isfinite(result.duration_minutes))

    def test_non_finite_accumulated_load_is_rejected(self):
        vehicle = replace(self.vehicle, capacity_liters=1e308)
        stops = list(self.stops)
        stops[1] = replace(stops[1], pickup_liters=1e308)
        stops[2] = replace(stops[2], pickup_liters=1e308)

        result = validate_route(
            RoutePlan("TRUCK-01", stops),
            vehicle,
            self.travel_costs,
        )

        self.assertFalse(result.valid)
        self.assertTrue(
            any("Collected load is not finite" in error
                for error in result.errors)
        )
        self.assertTrue(isfinite(result.max_load_liters))


if __name__ == "__main__":
    unittest.main()
