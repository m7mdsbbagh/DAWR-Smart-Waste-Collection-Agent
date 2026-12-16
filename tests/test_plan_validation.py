from dataclasses import replace
from decimal import Decimal
from unittest import TestCase

from src.dawr_domain import VehicleSpec, TravelCost

from src.planning_input import (
    CollectionJob,
    PlanningInput,
    PlanningVehicle,
)

from src.travel_matrix import TravelMatrix

from src.planning_types import CandidateRoute, OptimizationResult
from src.exact_reference import solve_exact_reference

from src.plan_validation import validate_candidate


class PlanValidationTests(TestCase):

    def setUp(self):

        self.vehicle = PlanningVehicle(
            code="V001",
            spec=VehicleSpec(
                vehicle_id="V001",
                capacity_liters=600,
                max_reloads=1,
                shift_limit_minutes=480,
                start_depot_id="D",
                reload_depot_id="D",
                end_depot_id="D",
            ),
        )

        self.planning = PlanningInput(
            jobs=(
                CollectionJob(
                    "C001", "C001", "A", Decimal("400")
                ),
                CollectionJob(
                    "C002", "C002", "B", Decimal("300")
                ),
            ),
            vehicles=(self.vehicle,),
            excluded_vehicles=(),
            decisions=(),
        )

        nodes = ("D", "A", "B")

        self.matrix = TravelMatrix(
            node_ids=nodes,
            costs={
                (origin, destination): TravelCost(
                    distance_km=0 if origin == destination else 1,
                    duration_minutes=0 if origin == destination else 2,
                )
                for origin in nodes
                for destination in nodes
            },
            source="offline_estimated",
            detour_factor=1,
            average_speed_kmh=30,
        )

        self.route = CandidateRoute(
            vehicle_id="V001",
            vehicle_code="V001",
            node_sequence=("D", "A", "D", "B", "D"),
            trip_loads_liters=(
                Decimal("400"),
                Decimal("300"),
            ),
            served_container_ids=("C001", "C002"),
            distance_km=4,
            duration_minutes=38,
        )

        self.candidate = OptimizationResult(
            status="candidate_found",
            routes=(self.route,),
            matrix_source=self.matrix.source,
        )

    def validate(self, route=None, planning=None, matrix=None):

        candidate = (
            self.candidate
            if route is None
            else replace(
                self.candidate,
                routes=(route,),
            )
        )

        return validate_candidate(
            planning or self.planning,
            matrix or self.matrix,
            candidate,
        )

    def test_valid_multi_trip_plan(self):

        report = self.validate()

        self.assertTrue(
            report.valid,
            report.errors,
        )

        result = report.routes["V001"]

        self.assertEqual(result.trip_count, 2)
        self.assertEqual(result.reload_count, 1)
        self.assertEqual(result.max_load_liters, 400)
        self.assertEqual(result.duration_minutes, 38)
        self.assertEqual(result.distance_km, 4)

    def test_exact_reference_plan_at_decimal_capacity_passes_validator(self):
        volumes = (
            Decimal("212.44"),
            Decimal("320.22"),
            Decimal("67.34"),
        )
        jobs = tuple(
            CollectionJob(
                f"C00{index}",
                f"C00{index}",
                node_id,
                volume,
            )
            for index, (node_id, volume) in enumerate(
                zip(("A", "B", "C"), volumes),
                start=1,
            )
        )
        planning = PlanningInput(
            jobs=jobs,
            vehicles=(self.vehicle,),
            excluded_vehicles=(),
            decisions=(),
        )
        nodes = ("D", "A", "B", "C")
        costs = {
            (origin, destination): TravelCost(
                distance_km=0.0 if origin == destination else 1.0,
                duration_minutes=0.0 if origin == destination else 1.0,
            )
            for origin in nodes
            for destination in nodes
        }
        matrix = TravelMatrix(
            node_ids=nodes,
            costs=costs,
            source="offline_estimated",
            detour_factor=1,
            average_speed_kmh=30,
        )

        candidate = solve_exact_reference(planning, matrix)
        self.assertEqual(candidate.status, "candidate_found")
        self.assertEqual(
            candidate.routes[0].trip_loads_liters,
            (Decimal("600.00"),),
        )

        report = validate_candidate(planning, matrix, candidate)

        self.assertTrue(report.valid, report.errors)
        self.assertEqual(
            report.routes[candidate.routes[0].vehicle_id].max_load_liters,
            600.0,
        )

    def test_capacity_violation(self):

        route = replace(
            self.route,
            node_sequence=("D", "A", "B", "D"),
            trip_loads_liters=(Decimal("700"),),
            distance_km=3,
            duration_minutes=26,
        )

        report = self.validate(route=route)

        self.assertFalse(report.valid)

        self.assertTrue(
            any(
                "capacity" in error.lower()
                for error in report.errors
            )
        )

    def test_missing_container(self):

        route = replace(
            self.route,
            node_sequence=("D", "A", "D"),
            trip_loads_liters=(Decimal("400"),),
            served_container_ids=("C001",),
            distance_km=2,
            duration_minutes=19,
        )

        report = self.validate(route=route)

        self.assertFalse(report.valid)

    def test_incorrect_reported_load(self):

        route = replace(
            self.route,
            trip_loads_liters=(
                Decimal("100"),
                Decimal("100"),
            ),
        )

        report = self.validate(route=route)

        self.assertFalse(report.valid)

        self.assertTrue(
            any(
                "loads mismatch" in error
                for error in report.errors
            )
        )

    def test_incorrect_reported_distance(self):

        route = replace(
            self.route,
            distance_km=1,
        )

        self.assertFalse(
            self.validate(route=route).valid
        )

    def test_incorrect_reported_duration(self):

        route = replace(
            self.route,
            duration_minutes=10,
        )

        self.assertFalse(
            self.validate(route=route).valid
        )

    def test_unknown_routing_node(self):

        route = replace(
            self.route,
            node_sequence=("D", "UNKNOWN", "D"),
        )

        self.assertFalse(
            self.validate(route=route).valid
        )

    def test_missing_travel_leg(self):

        costs = dict(self.matrix.costs)

        del costs[("D", "A")]

        matrix = replace(
            self.matrix,
            costs=costs,
        )

        self.assertFalse(
            self.validate(matrix=matrix).valid
        )

    def test_separate_end_depot_is_rejected(self):

        vehicle = replace(
            self.vehicle,
            spec=replace(
                self.vehicle.spec,
                end_depot_id="END",
            ),
        )

        planning = replace(
            self.planning,
            vehicles=(vehicle,),
        )

        self.assertFalse(
            self.validate(planning=planning).valid
        )

    def test_no_candidate_is_not_approved(self):

        candidate = replace(
            self.candidate,
            status="no_feasible_solution_found",
            routes=(),
        )

        report = validate_candidate(
            self.planning,
            self.matrix,
            candidate,
        )

        self.assertFalse(report.valid)
