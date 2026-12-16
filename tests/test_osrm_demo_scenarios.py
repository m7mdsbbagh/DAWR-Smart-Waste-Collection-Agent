from __future__ import annotations

import json
import sys
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from src.demo_scenarios import (
    build_vehicle_failure_demo_matrix,
    build_vehicle_failure_demo_scenario,
)
from src.osrm_demo_scenarios import (
    OSRM_DEMO_FAILED_VEHICLE_CODE,
    OSRM_DEMO_FIXTURE_PATH,
    OSRM_DEMO_SCENARIO_ID,
    build_osrm_integration_coordinates,
    build_osrm_integration_scenario,
    create_osrm_integration_recovery_snapshot,
    build_osrm_integration_weather_coordinates,
)
from src.travel_matrix import required_node_ids


class OSRMIntegrationScenarioTests(TestCase):
    def setUp(self):
        self.scenario = build_osrm_integration_scenario()

    def test_fixture_has_expected_synthetic_scope(self):
        self.assertEqual(self.scenario.scenario_id, OSRM_DEMO_SCENARIO_ID)
        self.assertEqual(self.scenario.failed_vehicle_code, OSRM_DEMO_FAILED_VEHICLE_CODE)
        self.assertEqual(len(self.scenario.planning.jobs), 18)
        self.assertEqual(len(self.scenario.planning.vehicles), 3)
        self.assertEqual(self.scenario.planning.collection_mode.value, "simulation")
        self.assertEqual(
            sum((job.pickup_liters for job in self.scenario.planning.jobs), Decimal("0")),
            Decimal("3240"),
        )

    def test_fixture_anchors_and_job_node_ids_are_unique(self):
        payload = json.loads(OSRM_DEMO_FIXTURE_PATH.read_text(encoding="utf-8"))
        anchors = payload["anchors"]
        jobs = self.scenario.planning.jobs
        self.assertEqual(len(anchors), 13)
        self.assertEqual(len({item["anchor_id"] for item in anchors}), 13)
        self.assertEqual(len({job.code for job in jobs}), 18)
        self.assertEqual(len({job.container_id for job in jobs}), 18)
        self.assertEqual(len({job.node_id for job in jobs}), 18)
        self.assertFalse(payload["metadata"]["operational_use_authorized"])

    def test_coordinates_are_sorted_by_required_node_ids(self):
        coordinates = build_osrm_integration_coordinates(self.scenario.planning)
        self.assertEqual(
            tuple(node.node_id for node in coordinates),
            required_node_ids(self.scenario.planning),
        )
        self.assertEqual(len(coordinates), 21)
        self.assertEqual(len({node.node_id for node in coordinates}), 21)

    def test_shared_collection_anchor_keeps_distinct_nodes_and_same_position(self):
        coordinates = {
            node.node_id: node
            for node in build_osrm_integration_coordinates(self.scenario.planning)
        }
        first = coordinates["N-C001"]
        second = coordinates["N-C002"]
        self.assertNotEqual(first.node_id, second.node_id)
        self.assertEqual(first.longitude, second.longitude)
        self.assertEqual(first.latitude, second.latitude)

    def test_weather_coordinates_use_thirteen_unique_fixture_anchors(self):
        coordinates = build_osrm_integration_weather_coordinates()
        self.assertEqual(len(coordinates), 13)
        self.assertEqual(len({(item.longitude, item.latitude) for item in coordinates}), 13)

    def test_recovery_removes_only_v002_and_rebuilds_twenty_coordinates(self):
        recovery = create_osrm_integration_recovery_snapshot(
            self.scenario.planning,
            self.scenario.failed_vehicle_code,
        )
        self.assertEqual(len(recovery.jobs), 18)
        self.assertEqual({v.code for v in recovery.vehicles}, {"V001", "V003"})
        self.assertEqual(
            [(item.code, item.reason) for item in recovery.excluded_vehicles],
            [("V002", "simulated_vehicle_failure")],
        )
        recovery_coordinates = build_osrm_integration_coordinates(recovery)
        self.assertEqual(len(recovery_coordinates), 20)
        self.assertNotIn("D002", {node.node_id for node in recovery_coordinates})
        self.assertIn("D001", {node.node_id for node in recovery_coordinates})
        self.assertIn("D003", {node.node_id for node in recovery_coordinates})
        self.assertEqual(len(self.scenario.planning.vehicles), 3)

    def test_recovery_can_remove_any_single_vehicle_and_rebuild_coordinates(self):
        for vehicle_code, expected_depot in (("V001", "D001"), ("V002", "D002"), ("V003", "D003")):
            with self.subTest(vehicle_code=vehicle_code):
                recovery = create_osrm_integration_recovery_snapshot(
                    self.scenario.planning, vehicle_code
                )
                self.assertEqual(len(recovery.jobs), 18)
                self.assertEqual(len(recovery.vehicles), 2)
                self.assertEqual(
                    {item.code for item in recovery.excluded_vehicles},
                    {vehicle_code},
                )
                coordinates = build_osrm_integration_coordinates(recovery)
                node_ids = {item.node_id for item in coordinates}
                self.assertEqual(len(coordinates), 20)
                self.assertNotIn(expected_depot, node_ids)

    def test_original_fixture_is_unchanged_and_remains_independent(self):
        old = build_vehicle_failure_demo_scenario()
        old_matrix, old_coordinates = build_vehicle_failure_demo_matrix(old.planning)
        new_coordinates = build_osrm_integration_coordinates(self.scenario.planning)
        self.assertEqual(old.failed_vehicle_code, "V002")
        self.assertEqual(len(old.planning.jobs), 18)
        self.assertEqual(len(old.planning.vehicles), 3)
        self.assertEqual(len(old_coordinates), 21)
        self.assertEqual(len(old_matrix.costs), 21 * 21)
        self.assertNotEqual(old_coordinates[0].longitude, new_coordinates[0].longitude)
        self.assertEqual(
            {job.node_id for job in old.planning.jobs},
            {job.node_id for job in self.scenario.planning.jobs},
        )

    def test_unknown_job_node_is_rejected(self):
        from dataclasses import replace

        changed_job = replace(self.scenario.planning.jobs[0], node_id="N-UNKNOWN")
        changed_planning = replace(
            self.scenario.planning,
            jobs=(changed_job,) + self.scenario.planning.jobs[1:],
        )
        with self.assertRaisesRegex(ValueError, "complete OSRM fixture job set"):
            build_osrm_integration_coordinates(changed_planning)

    def test_changed_job_volume_is_rejected(self):
        from dataclasses import replace

        changed_job = replace(self.scenario.planning.jobs[0], pickup_liters=Decimal("181"))
        changed_planning = replace(
            self.scenario.planning,
            jobs=(changed_job,) + self.scenario.planning.jobs[1:],
        )
        with self.assertRaisesRegex(ValueError, "does not match the OSRM fixture contract"):
            build_osrm_integration_coordinates(changed_planning)

    def test_fixture_builder_does_not_import_database_or_call_providers(self):
        with patch.dict(sys.modules, {"src.database": None}):
            scenario = build_osrm_integration_scenario()
            coordinates = build_osrm_integration_coordinates(scenario.planning)
        self.assertEqual(len(coordinates), 21)


if __name__ == "__main__":
    import unittest

    unittest.main()
