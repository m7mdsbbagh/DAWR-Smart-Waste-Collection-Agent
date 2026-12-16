from collections import Counter
from math import isfinite
from unittest import TestCase

from src.demo_scenarios import (
    DEMO_FAILED_VEHICLE_CODE,
    DEMO_JOB_COUNT,
    DEMO_MATRIX_SOURCE,
    build_vehicle_failure_demo_matrix,
    build_vehicle_failure_demo_scenario,
    create_vehicle_unavailable_snapshot,
)
from src.dawr_domain import RoutePlan, RouteStop, validate_collection_plan
from src.plan_validation import validate_candidate
from src.planning_input import screen_capacity
from src.route_optimizer import optimize_routes


class VehicleFailureDemoFixtureTests(TestCase):

    @classmethod
    def setUpClass(cls):
        cls.scenario = build_vehicle_failure_demo_scenario()
        cls.baseline = cls.scenario.planning
        cls.recovery = create_vehicle_unavailable_snapshot(
            cls.baseline,
            cls.scenario.failed_vehicle_code,
        )

    def test_scenario_has_three_vehicles_and_eighteen_jobs(self):
        self.assertEqual(len(self.baseline.vehicles), 3)
        self.assertEqual(len(self.baseline.jobs), DEMO_JOB_COUNT)
        self.assertEqual(
            {vehicle.code for vehicle in self.baseline.vehicles},
            {"V001", "V002", "V003"},
        )

    def test_failure_snapshot_is_immutable_and_capacity_screen_is_ready(self):
        self.assertEqual(len(self.baseline.vehicles), 3)
        self.assertEqual(len(self.recovery.vehicles), 2)
        self.assertNotIn(
            DEMO_FAILED_VEHICLE_CODE,
            {vehicle.code for vehicle in self.recovery.vehicles},
        )
        self.assertEqual(len(self.baseline.excluded_vehicles), 0)
        self.assertEqual(
            self.recovery.excluded_vehicles[-1].reason,
            "simulated_vehicle_failure",
        )

        screen = screen_capacity(
            self.recovery.jobs,
            self.recovery.vehicles,
        )
        self.assertTrue(screen.ready, screen.blockers)
        self.assertEqual(screen.total_demand_liters, 3240)
        self.assertEqual(screen.theoretical_capacity_liters, 3600)

    def test_unknown_vehicle_cannot_be_removed(self):
        with self.assertRaises(ValueError):
            create_vehicle_unavailable_snapshot(
                self.baseline,
                "V999",
            )

    def test_constructive_baseline_and_recovery_witnesses_are_domain_feasible(self):
        cases = (
            (
                self.baseline,
                {
                    "V001": ((1, 2, 3), (4, 5, 6)),
                    "V002": ((7, 8, 9), (10, 11, 12)),
                    "V003": ((13, 14, 15), (16, 17, 18)),
                },
            ),
            (
                self.recovery,
                {
                    "V001": ((1, 2, 3), (4, 5, 6), (7, 8, 9)),
                    "V003": ((13, 14, 15), (16, 17, 18), (10, 11, 12)),
                },
            ),
        )

        for planning, assignments in cases:
            matrix, _ = build_vehicle_failure_demo_matrix(planning)
            jobs_by_number = {
                int(job.code[1:]): job
                for job in planning.jobs
            }
            vehicles = {
                vehicle.spec.vehicle_id: vehicle.spec
                for vehicle in planning.vehicles
            }
            plans = []

            for vehicle_code, trips in assignments.items():
                depot_id = vehicles[vehicle_code].start_depot_id
                stops = [RouteStop(kind="start", node_id=depot_id)]

                for trip_index, job_numbers in enumerate(trips):
                    for job_number in job_numbers:
                        job = jobs_by_number[job_number]
                        stops.append(
                            RouteStop(
                                kind="pickup",
                                node_id=job.node_id,
                                container_id=job.container_id,
                                pickup_liters=float(job.pickup_liters),
                                service_minutes=5,
                            )
                        )

                    is_final_trip = trip_index == len(trips) - 1
                    stops.append(
                        RouteStop(
                            kind="unload",
                            node_id=depot_id,
                            service_minutes=10,
                            continue_after_unload=not is_final_trip,
                        )
                    )

                stops.append(RouteStop(kind="end", node_id=depot_id))
                plans.append(
                    RoutePlan(
                        vehicle_id=vehicle_code,
                        stops=tuple(stops),
                    )
                )

            valid, errors, results = validate_collection_plan(
                plans=plans,
                vehicles=vehicles,
                travel_costs=matrix.costs,
                expected_container_ids={
                    job.container_id for job in planning.jobs
                },
            )
            self.assertTrue(valid, errors)
            self.assertEqual(errors, ())
            self.assertEqual(set(results), set(assignments))

            for vehicle_id, result in results.items():
                spec = vehicles[vehicle_id]
                self.assertLessEqual(result.max_load_liters, spec.capacity_liters)
                self.assertLessEqual(result.reload_count, spec.max_reloads)
                self.assertLessEqual(result.duration_minutes, spec.shift_limit_minutes)

    def test_demo_matrix_is_complete_finite_and_directed(self):
        matrix, coordinates = build_vehicle_failure_demo_matrix(
            self.baseline
        )
        self.assertEqual(matrix.source, DEMO_MATRIX_SOURCE)
        self.assertEqual(len(coordinates), 21)
        self.assertEqual(len(matrix.node_ids), 21)
        self.assertEqual(len(matrix.costs), 21 * 21)

        for origin in matrix.node_ids:
            diagonal = matrix.get_cost(origin, origin)
            self.assertEqual(diagonal.distance_km, 0.0)
            self.assertEqual(diagonal.duration_minutes, 0.0)
            for destination in matrix.node_ids:
                cost = matrix.get_cost(origin, destination)
                self.assertTrue(isfinite(cost.distance_km))
                self.assertTrue(isfinite(cost.duration_minutes))
                self.assertGreaterEqual(cost.distance_km, 0.0)
                self.assertGreaterEqual(cost.duration_minutes, 0.0)

        forward = matrix.get_cost("D001", "D002")
        reverse = matrix.get_cost("D002", "D001")
        self.assertNotEqual(forward.distance_km, reverse.distance_km)
        self.assertNotEqual(forward.duration_minutes, reverse.duration_minutes)


class VehicleFailureDemoSolverIntegrationTests(TestCase):

    @classmethod
    def setUpClass(cls):
        scenario = build_vehicle_failure_demo_scenario()
        cls.baseline = scenario.planning
        cls.recovery = create_vehicle_unavailable_snapshot(
            cls.baseline,
            scenario.failed_vehicle_code,
        )

    def _run_and_assert_valid(self, planning):
        matrix, coordinates = build_vehicle_failure_demo_matrix(planning)
        candidate = optimize_routes(
            planning,
            matrix,
            coordinates,
            runtime_seconds=10.0,
        )
        self.assertEqual(
            candidate.status,
            "candidate_found",
            candidate.message,
        )

        report = validate_candidate(planning, matrix, candidate)
        self.assertTrue(report.valid, report.errors)
        self.assertEqual(report.errors, ())

        expected = Counter(job.container_id for job in planning.jobs)
        actual = Counter(
            container_id
            for route in candidate.routes
            for container_id in route.served_container_ids
        )
        self.assertEqual(actual, expected)

        vehicles = {
            vehicle.spec.vehicle_id: vehicle.spec
            for vehicle in planning.vehicles
        }
        for route in candidate.routes:
            spec = vehicles[route.vehicle_id]
            verified = report.routes[route.vehicle_id]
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

        return candidate

    def test_baseline_plan_serves_every_job_and_passes_independent_validation(self):
        candidate = self._run_and_assert_valid(self.baseline)
        self.assertEqual(len(candidate.routes), 3)
        self.assertEqual(
            {route.vehicle_id for route in candidate.routes},
            {"V001", "V002", "V003"},
        )
        self.assertEqual(candidate.matrix_source, DEMO_MATRIX_SOURCE)

    def test_two_remaining_vehicles_recover_all_jobs_after_failure(self):
        candidate = self._run_and_assert_valid(self.recovery)
        self.assertEqual(len(candidate.routes), 2)
        self.assertEqual(
            {route.vehicle_id for route in candidate.routes},
            {"V001", "V003"},
        )
        self.assertEqual(candidate.matrix_source, DEMO_MATRIX_SOURCE)
