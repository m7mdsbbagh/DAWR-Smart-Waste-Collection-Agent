from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from src.dawr_domain import (
    VehicleSpec,
    TravelCost,
)

from src.planning_input import (
    CollectionJob,
    PlanningInput,
    PlanningVehicle,
    screen_capacity,
)

from src.travel_matrix import (
    NodeCoordinate,
    TravelMatrix,
    required_node_ids,
)

from src.planning_service import generate_plan
from src.route_optimizer import optimize_routes


class SolverIntegrationTests(TestCase):

    def test_pyvrp_boundary_rejects_fractional_reload_limit(self):
        invalid_vehicle = self.make_vehicle(1, reloads=1.5)
        malformed_planning = SimpleNamespace(
            jobs=(),
            vehicles=(invalid_vehicle,),
        )
        with self.assertRaisesRegex(ValueError, "max_reloads must be an integer"):
            optimize_routes(malformed_planning, None, ())

    @staticmethod
    def make_job(number, volume):

        code = f"C{number:03d}"

        return CollectionJob(
            container_id=code,
            code=code,
            node_id=f"NODE-{code}",
            pickup_liters=Decimal(str(volume)),
        )

    @staticmethod
    def make_vehicle(
        number,
        capacity=600,
        reloads=1,
        depot="D001",
        shift=480,
    ):

        code = f"V{number:03d}"

        return PlanningVehicle(
            code=code,
            spec=VehicleSpec(
                vehicle_id=code,
                capacity_liters=capacity,
                max_reloads=reloads,
                shift_limit_minutes=shift,
                start_depot_id=depot,
                reload_depot_id=depot,
                end_depot_id=depot,
            ),
        )

    @staticmethod
    def make_planning(jobs, vehicles):

        return PlanningInput(
            jobs=tuple(jobs),
            vehicles=tuple(vehicles),
            excluded_vehicles=(),
            decisions=(),
        )

    @staticmethod
    def matrix_provider(planning):

        node_ids = required_node_ids(planning)

        coordinates = tuple(
            NodeCoordinate(
                node_id=node_id,
                longitude=35.0 + index * 0.001,
                latitude=31.0 + index * 0.001,
            )
            for index, node_id in enumerate(node_ids)
        )

        costs = {}

        for i, origin in enumerate(node_ids):

            for j, destination in enumerate(node_ids):

                if i == j:
                    distance = 0.0
                    duration = 0.0

                elif i < j:
                    distance = 1.0
                    duration = 2.0

                else:
                    distance = 2.0
                    duration = 3.0

                costs[(origin, destination)] = TravelCost(
                    distance_km=distance,
                    duration_minutes=duration,
                )

        matrix = TravelMatrix(
            node_ids=node_ids,
            costs=costs,
            source="synthetic_test",
            detour_factor=1.0,
            average_speed_kmh=30.0,
        )

        return matrix, coordinates

    def assert_valid_coverage(self, outcome, planning):

        self.assertTrue(
            outcome.valid,
            outcome.reasons,
        )

        self.assertEqual(
            outcome.status,
            "validated_plan",
        )

        self.assertEqual(outcome.solver, "pyvrp")

        self.assertFalse(outcome.optimality_proven)

        self.assertEqual(
            len(outcome.validation.errors),
            0,
        )

        expected = sorted(
            job.container_id
            for job in planning.jobs
        )

        actual = sorted(
            container_id
            for route in outcome.candidate.routes
            for container_id in route.served_container_ids
        )

        self.assertEqual(actual, expected)

        self.assertEqual(
            len(actual),
            len(set(actual)),
        )

        vehicles = {
            vehicle.spec.vehicle_id: vehicle.spec
            for vehicle in planning.vehicles
        }

        for route in outcome.candidate.routes:

            spec = vehicles[route.vehicle_id]
            verified = outcome.validation.routes[
                route.vehicle_id
            ]

            self.assertTrue(verified.valid)

            self.assertLessEqual(
                verified.max_load_liters,
                spec.capacity_liters,
            )

            self.assertLessEqual(
                verified.reload_count,
                spec.max_reloads,
            )

            self.assertLessEqual(
                verified.duration_minutes,
                spec.shift_limit_minutes,
            )

            self.assertEqual(
                route.node_sequence[0],
                spec.start_depot_id,
            )

            self.assertEqual(
                route.node_sequence[-1],
                spec.end_depot_id,
            )

    def test_pyvrp_minimizes_duration_over_distance(self):
        depot = "D001"
        first = self.make_job(1, 100)
        second = self.make_job(2, 100)
        planning = self.make_planning(
            jobs=(first, second),
            vehicles=(self.make_vehicle(1, reloads=0, depot=depot),),
        )

        node_ids = required_node_ids(planning)
        coordinates = tuple(
            NodeCoordinate(
                node_id=node_id,
                longitude=35.0 + index * 0.001,
                latitude=31.0 + index * 0.001,
            )
            for index, node_id in enumerate(node_ids)
        )

        # The route through first -> second is shorter but slower.
        # The route through second -> first is longer but faster.
        directed_costs = {
            (depot, first.node_id): TravelCost(1.0, 8.0),
            (first.node_id, second.node_id): TravelCost(1.0, 8.0),
            (second.node_id, depot): TravelCost(1.0, 8.0),
            (depot, second.node_id): TravelCost(3.0, 1.0),
            (second.node_id, first.node_id): TravelCost(3.0, 1.0),
            (first.node_id, depot): TravelCost(3.0, 1.0),
        }
        costs = {
            (origin, destination): (
                TravelCost(0.0, 0.0)
                if origin == destination
                else directed_costs[(origin, destination)]
            )
            for origin in node_ids
            for destination in node_ids
        }
        matrix = TravelMatrix(
            node_ids=node_ids,
            costs=costs,
            source="synthetic_objective_test",
            detour_factor=1.0,
            average_speed_kmh=30.0,
        )

        result = optimize_routes(
            planning,
            matrix,
            coordinates,
            runtime_seconds=5.0,
        )

        self.assertEqual(result.status, "candidate_found", result.message)
        self.assertEqual(
            result.routes[0].node_sequence,
            (depot, second.node_id, first.node_id, depot),
        )
        self.assertAlmostEqual(result.total_distance_km, 9.0)
        self.assertAlmostEqual(result.total_duration_minutes, 23.0)

    def test_pyvrp_matches_exact_per_leg_second_ceiling(self):
        depot = "D001"
        first = self.make_job(1, 100)
        second = self.make_job(2, 100)
        planning = self.make_planning(
            jobs=(first, second),
            vehicles=(
                self.make_vehicle(
                    1,
                    reloads=0,
                    depot=depot,
                    shift=24,
                ),
            ),
        )
        node_ids = required_node_ids(planning)
        coordinates = tuple(
            NodeCoordinate(
                node_id=node_id,
                longitude=35.0 + index * 0.001,
                latitude=31.0 + index * 0.001,
            )
            for index, node_id in enumerate(node_ids)
        )

        directed_costs = {
            (depot, first.node_id): TravelCost(3.0, 59.9 / 60),
            (first.node_id, second.node_id): TravelCost(3.0, 59.9 / 60),
            (second.node_id, depot): TravelCost(3.0, 59.9 / 60),
            (depot, second.node_id): TravelCost(1.0, 58.1 / 60),
            (second.node_id, first.node_id): TravelCost(1.0, 58.1 / 60),
            (first.node_id, depot): TravelCost(1.0, 63.3 / 60),
        }
        matrix = TravelMatrix(
            node_ids=node_ids,
            costs={
                (origin, destination): (
                    TravelCost(0.0, 0.0)
                    if origin == destination
                    else directed_costs[(origin, destination)]
                )
                for origin in node_ids
                for destination in node_ids
            },
            source="synthetic_duration_precision_test",
            detour_factor=1.0,
            average_speed_kmh=30.0,
        )

        result = optimize_routes(
            planning,
            matrix,
            coordinates,
            runtime_seconds=5.0,
        )

        self.assertEqual(result.status, "candidate_found", result.message)
        self.assertEqual(
            result.routes[0].node_sequence,
            (depot, first.node_id, second.node_id, depot),
        )
        self.assertEqual(result.total_duration_seconds, 1380)
        self.assertAlmostEqual(result.total_duration_minutes, 23.0)
        self.assertAlmostEqual(result.total_distance_km, 9.0)

    def test_multiple_vehicles_and_distinct_depots(self):

        planning = self.make_planning(
            jobs=(
                self.make_job(1, 400),
                self.make_job(2, 400),
                self.make_job(3, 400),
            ),
            vehicles=(
                self.make_vehicle(
                    1,
                    reloads=1,
                    depot="D001",
                ),
                self.make_vehicle(
                    2,
                    reloads=0,
                    depot="D002",
                ),
            ),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.matrix_provider,
        )

        self.assert_valid_coverage(outcome, planning)

        self.assertEqual(
            len(outcome.candidate.routes),
            2,
        )

        self.assertEqual(
            sum(
                result.trip_count
                for result in outcome.validation.routes.values()
            ),
            3,
        )

        self.assertEqual(
            sum(
                result.reload_count
                for result in outcome.validation.routes.values()
            ),
            1,
        )

    def test_eight_jobs_switch_to_pyvrp(self):

        planning = self.make_planning(
            jobs=tuple(
                self.make_job(number, 100)
                for number in range(1, 9)
            ),
            vehicles=(
                self.make_vehicle(
                    1,
                    capacity=600,
                    reloads=1,
                ),
            ),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.matrix_provider,
        )

        self.assert_valid_coverage(outcome, planning)

        self.assertEqual(
            len(outcome.candidate.routes),
            1,
        )

        route = outcome.candidate.routes[0]

        self.assertEqual(
            len(route.trip_loads_liters),
            2,
        )

        self.assertEqual(
            sum(route.trip_loads_liters),
            Decimal("800"),
        )

    def test_impossible_distribution_not_approved(self):

        planning = self.make_planning(
            jobs=(
                self.make_job(1, 350),
                self.make_job(2, 350),
                self.make_job(3, 350),
            ),
            vehicles=(
                self.make_vehicle(1, reloads=0),
                self.make_vehicle(2, reloads=0),
            ),
        )

        screen = screen_capacity(
            planning.jobs,
            planning.vehicles,
        )

        self.assertTrue(screen.ready)

        self.assertEqual(
            screen.total_demand_liters,
            Decimal("1050"),
        )

        self.assertEqual(
            screen.theoretical_capacity_liters,
            Decimal("1200"),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.matrix_provider,
        )

        self.assertFalse(outcome.valid)

        self.assertEqual(outcome.solver, "pyvrp")

        self.assertEqual(
            outcome.status,
            "no_feasible_solution_found",
        )

        self.assertFalse(outcome.optimality_proven)
