from __future__ import annotations

import unittest
from collections import Counter
from decimal import Decimal
from importlib.util import find_spec
from unittest import TestCase
from unittest.mock import patch

from src.dawr_domain import TravelCost
from src.demo_scenarios import create_vehicle_unavailable_snapshot
from src.osrm_demo_scenarios import (
    build_osrm_integration_coordinates,
    build_osrm_integration_scenario,
    create_osrm_integration_recovery_snapshot,
)
from src.plan_validation import validate_candidate
from src.planning_service import generate_plan
from src.planning_types import CandidateRoute, OptimizationResult
from src.road_matrix import RoadMatrix, parse_osrm_response
from src.travel_matrix import required_node_ids


class OSRMFixturePlanningContractTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = build_osrm_integration_scenario()

    def _matrix(self, planning):
        coordinates = build_osrm_integration_coordinates(planning)
        size = len(coordinates)
        distances = []
        durations = []
        for origin in coordinates:
            distance_row = []
            duration_row = []
            for destination in coordinates:
                same_position = (
                    origin.longitude == destination.longitude
                    and origin.latitude == destination.latitude
                )
                distance_row.append(0 if same_position else 1000)
                duration_row.append(0 if same_position else 120)
            distances.append(distance_row)
            durations.append(duration_row)
        payload = {
            "code": "Ok",
            "distances": distances,
            "durations": durations,
            "sources": [{"distance": 1.0} for _ in coordinates],
            "destinations": [{"distance": 1.0} for _ in coordinates],
        }
        matrix = parse_osrm_response(payload, coordinates, max_snap_meters=100)
        self.assertEqual(matrix.source, "osrm_driving")
        self.assertEqual(matrix.node_ids, required_node_ids(planning))
        self.assertEqual(len(matrix.costs), size * size)
        return matrix, coordinates

    def _candidate_witness(self, planning, matrix):
        ordered_jobs = sorted(planning.jobs, key=lambda item: item.code)
        vehicles = sorted(planning.vehicles, key=lambda item: item.code)
        jobs_per_vehicle = len(ordered_jobs) // len(vehicles)
        if jobs_per_vehicle * len(vehicles) != len(ordered_jobs):
            raise AssertionError("Test witness expects evenly divisible jobs")

        routes = []
        for vehicle_index, vehicle in enumerate(vehicles):
            assigned = ordered_jobs[
                vehicle_index * jobs_per_vehicle : (vehicle_index + 1) * jobs_per_vehicle
            ]
            depot = vehicle.spec.start_depot_id
            sequence = [depot]
            trip_loads = []
            for trip_index in range(0, len(assigned), 3):
                if trip_index:
                    sequence.append(vehicle.spec.reload_depot_id)
                trip_jobs = assigned[trip_index : trip_index + 3]
                sequence.extend(job.node_id for job in trip_jobs)
                trip_loads.append(sum((job.pickup_liters for job in trip_jobs), start=Decimal("0")))
            sequence.append(vehicle.spec.end_depot_id)

            distance_km = 0.0
            duration_minutes = 0.0
            jobs_by_node = {job.node_id: job for job in planning.jobs}
            edges = tuple(zip(sequence, sequence[1:]))
            for edge_index, (origin, destination) in enumerate(edges):
                cost = matrix.get_cost(origin, destination)
                distance_km += cost.distance_km
                duration_minutes += cost.duration_minutes
                if destination in jobs_by_node:
                    duration_minutes += 5
                elif (
                    destination == vehicle.spec.reload_depot_id
                    and edge_index < len(edges) - 1
                ):
                    duration_minutes += 10
            duration_minutes += 10  # Final unload at the end depot.

            routes.append(
                CandidateRoute(
                    vehicle_id=vehicle.spec.vehicle_id,
                    vehicle_code=vehicle.code,
                    node_sequence=tuple(sequence),
                    trip_loads_liters=tuple(trip_loads),
                    served_container_ids=tuple(job.container_id for job in assigned),
                    distance_km=distance_km,
                    duration_minutes=duration_minutes,
                )
            )

        return OptimizationResult(
            status="candidate_found",
            routes=tuple(routes),
            matrix_source=matrix.source,
        )

    def _assert_validated_workflow(self, planning):
        matrix, coordinates = self._matrix(planning)
        candidate = self._candidate_witness(planning, matrix)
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
        return matrix, coordinates, candidate

    def test_baseline_osrm_matrix_contract_and_independent_validation(self):
        matrix, coordinates, candidate = self._assert_validated_workflow(
            self.scenario.planning
        )
        self.assertEqual(len(coordinates), 21)
        self.assertEqual(len(matrix.costs), 21 * 21)
        self.assertEqual(len(candidate.routes), 3)

    def test_recovery_rebuilds_matrix_and_validates_all_eighteen_jobs(self):
        recovery = create_osrm_integration_recovery_snapshot(
            self.scenario.planning,
            self.scenario.failed_vehicle_code,
        )
        matrix, coordinates, candidate = self._assert_validated_workflow(recovery)
        self.assertEqual(len(coordinates), 20)
        self.assertEqual(len(matrix.costs), 20 * 20)
        self.assertEqual(len(candidate.routes), 2)
        self.assertEqual(
            {vehicle.code for vehicle in recovery.vehicles},
            {"V001", "V003"},
        )

    def test_v001_failure_rebuilds_matrix_and_validates_all_eighteen_jobs(self):
        recovery = create_osrm_integration_recovery_snapshot(
            self.scenario.planning,
            "V001",
        )
        matrix, coordinates, candidate = self._assert_validated_workflow(recovery)
        self.assertEqual(len(coordinates), 20)
        self.assertEqual(len(matrix.costs), 20 * 20)
        self.assertEqual(len(candidate.routes), 2)
        self.assertEqual(
            {vehicle.code for vehicle in recovery.vehicles},
            {"V002", "V003"},
        )
        self.assertEqual(
            sum(len(route.served_container_ids) for route in candidate.routes),
            18,
        )

    def test_generate_plan_uses_independent_validator_for_baseline_and_recovery(self):
        for planning in (
            self.scenario.planning,
            create_vehicle_unavailable_snapshot(self.scenario.planning, "V002"),
        ):
            matrix, coordinates = self._matrix(planning)
            witness = self._candidate_witness(planning, matrix)
            with patch("src.planning_service.optimize_routes", return_value=witness):
                outcome = generate_plan(
                    planning,
                    matrix_provider=lambda _planning, m=matrix, c=coordinates: (m, c),
                    solver_runtime_seconds=10.0,
                )
            self.assertTrue(outcome.valid, outcome.reasons)
            self.assertIsNotNone(outcome.validation)
            self.assertTrue(outcome.validation.valid)

    @unittest.skipUnless(find_spec("pyvrp") is not None, "PyVRP is required for live solver integration")
    def test_pyvrp_solver_finds_valid_baseline_and_recovery_candidates(self):
        for planning in (
            self.scenario.planning,
            create_osrm_integration_recovery_snapshot(
                self.scenario.planning,
                self.scenario.failed_vehicle_code,
            ),
        ):
            matrix, coordinates = self._matrix(planning)
            outcome = generate_plan(
                planning,
                matrix_provider=lambda _planning, m=matrix, c=coordinates: (m, c),
                solver_runtime_seconds=10.0,
            )
            self.assertTrue(outcome.valid, outcome.reasons)
            self.assertEqual(outcome.candidate.matrix_source, "osrm_driving")
            self.assertTrue(outcome.validation.valid)


if __name__ == "__main__":
    import unittest

    unittest.main()
