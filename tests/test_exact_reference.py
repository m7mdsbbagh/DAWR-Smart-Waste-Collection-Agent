from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from src.dawr_domain import TravelCost

from src.exact_reference import duration_gap_vs_exact, solve_exact_reference
from src.plan_validation import validate_candidate

from planning_fixtures import make_exact_reference_fixture


class ExactReferenceTests(TestCase):

    def setUp(self):
        (
            self.planning,
            self.matrix,
            self.vehicle,
        ) = make_exact_reference_fixture()

    def test_exact_reference_rejects_fractional_reload_limit(self):
        invalid_vehicle = replace(
            self.vehicle,
            spec=replace(self.vehicle.spec, max_reloads=1.5),
        )
        # Deliberately bypass PlanningInput construction to prove the exact
        # solver also protects its own public boundary.
        malformed_planning = SimpleNamespace(
            jobs=self.planning.jobs,
            vehicles=(invalid_vehicle,),
        )
        with self.assertRaisesRegex(ValueError, "max_reloads must be an integer"):
            solve_exact_reference(malformed_planning, self.matrix)

    def test_exact_multi_trip_solution(self):

        result = solve_exact_reference(
            self.planning,
            self.matrix,
        )

        self.assertEqual(
            result.status,
            "candidate_found",
        )

        self.assertEqual(result.total_distance_km, 4)
        self.assertEqual(result.total_duration_minutes, 38)

        self.assertEqual(
            len(result.routes[0].trip_loads_liters),
            2,
        )

        report = validate_candidate(
            self.planning,
            self.matrix,
            result,
        )

        self.assertTrue(report.valid, report.errors)

    def test_single_trip_is_selected_when_it_is_faster(self):

        planning = replace(
            self.planning,
            jobs=tuple(
                replace(
                    job,
                    pickup_liters=Decimal("200"),
                )
                for job in self.planning.jobs
            ),
        )

        result = solve_exact_reference(
            planning,
            self.matrix,
        )

        self.assertEqual(result.total_distance_km, 3)
        self.assertEqual(result.total_duration_minutes, 26)

        self.assertEqual(
            len(result.routes[0].trip_loads_liters),
            1,
        )

    def test_shorter_duration_is_primary_over_distance(self):
        vehicle = replace(
            self.vehicle,
            spec=replace(
                self.vehicle.spec,
                max_reloads=0,
            ),
        )
        planning = replace(
            self.planning,
            vehicles=(vehicle,),
            jobs=tuple(
                replace(job, pickup_liters=Decimal("100"))
                for job in self.planning.jobs
            ),
        )

        # D-A-B-D is shorter (3 km) but slower (24 min travel).
        # D-B-A-D is longer (9 km) but faster (3 min travel).
        directed_costs = {
            ("D", "A"): TravelCost(1.0, 8.0),
            ("A", "B"): TravelCost(1.0, 8.0),
            ("B", "D"): TravelCost(1.0, 8.0),
            ("D", "B"): TravelCost(3.0, 1.0),
            ("B", "A"): TravelCost(3.0, 1.0),
            ("A", "D"): TravelCost(3.0, 1.0),
        }
        costs = {
            (origin, destination): (
                TravelCost(0.0, 0.0)
                if origin == destination
                else directed_costs[(origin, destination)]
            )
            for origin in self.matrix.node_ids
            for destination in self.matrix.node_ids
        }
        matrix = replace(self.matrix, costs=costs)

        result = solve_exact_reference(planning, matrix)

        self.assertEqual(result.status, "candidate_found")
        self.assertEqual(
            result.routes[0].node_sequence,
            ("D", "B", "A", "D"),
        )
        self.assertEqual(result.total_distance_km, 9.0)
        self.assertEqual(result.total_duration_minutes, 23.0)

    def test_exact_reference_matches_per_leg_integer_second_objective(self):
        vehicle = replace(
            self.vehicle,
            spec=replace(
                self.vehicle.spec,
                max_reloads=0,
                shift_limit_minutes=24,
            ),
        )
        planning = replace(
            self.planning,
            vehicles=(vehicle,),
            jobs=tuple(
                replace(job, pickup_liters=Decimal("100"))
                for job in self.planning.jobs
            ),
        )

        # Raw sums favour D-B-A-D by 0.2 seconds, but independent per-edge
        # ceiling produces 180 s for D-A-B-D and 182 s for D-B-A-D.
        directed_costs = {
            ("D", "A"): TravelCost(3.0, 59.9 / 60),
            ("A", "B"): TravelCost(3.0, 59.9 / 60),
            ("B", "D"): TravelCost(3.0, 59.9 / 60),
            ("D", "B"): TravelCost(1.0, 58.1 / 60),
            ("B", "A"): TravelCost(1.0, 58.1 / 60),
            ("A", "D"): TravelCost(1.0, 63.3 / 60),
        }
        matrix = replace(
            self.matrix,
            costs={
                (origin, destination): (
                    TravelCost(0.0, 0.0)
                    if origin == destination
                    else directed_costs[(origin, destination)]
                )
                for origin in self.matrix.node_ids
                for destination in self.matrix.node_ids
            },
        )

        result = solve_exact_reference(planning, matrix)

        self.assertEqual(result.status, "candidate_found")
        self.assertEqual(
            result.routes[0].node_sequence,
            ("D", "A", "B", "D"),
        )
        self.assertEqual(result.total_duration_seconds, 1380)
        self.assertEqual(result.total_duration_minutes, 23.0)
        self.assertEqual(result.total_distance_km, 9.0)

    def test_benchmark_gap_uses_duration_and_keeps_distance_separate(self):
        from src.planning_types import CandidateRoute, OptimizationResult

        reference = OptimizationResult(
            status="candidate_found",
            routes=(CandidateRoute(
                vehicle_id="V001",
                vehicle_code="V001",
                node_sequence=("D", "A", "D"),
                trip_loads_liters=(Decimal("100"),),
                served_container_ids=("C001",),
                distance_km=9.0,
                duration_minutes=30.0,
            ),),
            matrix_source="synthetic",
        )
        candidate = OptimizationResult(
            status="candidate_found",
            routes=(CandidateRoute(
                vehicle_id="V001",
                vehicle_code="V001",
                node_sequence=("D", "B", "D"),
                trip_loads_liters=(Decimal("100"),),
                served_container_ids=("C001",),
                distance_km=1.0,
                duration_minutes=31.0,
            ),),
            matrix_source="synthetic",
        )

        extra_seconds, gap_percent = duration_gap_vs_exact(
            reference,
            candidate,
        )

        self.assertEqual(extra_seconds, 60)
        self.assertAlmostEqual(gap_percent, 100 / 30)

    def test_insufficient_capacity(self):

        vehicle = replace(
            self.vehicle,
            spec=replace(
                self.vehicle.spec,
                max_reloads=0,
            ),
        )

        planning = replace(
            self.planning,
            vehicles=(vehicle,),
        )

        result = solve_exact_reference(
            planning,
            self.matrix,
        )

        self.assertEqual(
            result.status,
            "no_feasible_solution_found",
        )

    def test_shift_limit_enforced(self):

        vehicle = replace(
            self.vehicle,
            spec=replace(
                self.vehicle.spec,
                shift_limit_minutes=30,
            ),
        )

        planning = replace(
            self.planning,
            vehicles=(vehicle,),
        )

        result = solve_exact_reference(
            planning,
            self.matrix,
        )

        self.assertEqual(
            result.status,
            "no_feasible_solution_found",
        )

    def test_multiple_vehicles_not_supported(self):

        planning = replace(
            self.planning,
            vehicles=(
                self.vehicle,
                self.vehicle,
            ),
        )

        with self.assertRaises(ValueError):

            solve_exact_reference(
                planning,
                self.matrix,
            )

    def test_reference_job_limit(self):

        planning = replace(
            self.planning,
            jobs=tuple(
                self.planning.jobs[0]
                for _ in range(8)
            ),
        )

        with self.assertRaises(ValueError):

            solve_exact_reference(
                planning,
                self.matrix,
            )
