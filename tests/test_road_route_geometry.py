from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.dawr_domain import NodeCoordinate, TravelCost
from src.road_matrix import RoadMatrix, RoadRoutingError
from src.road_route_geometry import (
    RouteGeometryError,
    build_osrm_route_geometry,
    build_osrm_route_url,
    build_session_route_map,
    parse_osrm_route_response,
)


class RouteGeometryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.coordinates = (
            NodeCoordinate("D001", 35.870759, 32.520906),
            NodeCoordinate("N-C001", 35.866170, 32.532103),
        )
        self.matrix = RoadMatrix(
            node_ids=("D001", "N-C001"),
            costs={
                ("D001", "D001"): TravelCost(0.0, 0.0),
                ("D001", "N-C001"): TravelCost(1.0, 1.0),
                ("N-C001", "D001"): TravelCost(1.0, 1.0),
                ("N-C001", "N-C001"): TravelCost(0.0, 0.0),
            },
            snap_distances_meters={"D001": 2.0, "N-C001": 3.0},
        )
        self.payload = {
            "code": "Ok",
            "waypoints": [
                {"name": "Depot Road", "location": [35.870760, 32.520907], "distance": 2.0},
                {"name": "Collection Road", "location": [35.866171, 32.532104], "distance": 3.0},
            ],
            "routes": [{
                "distance": 1000.0,
                "duration": 60.0,
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [35.870760, 32.520907],
                        [35.868000, 32.526000],
                        [35.866171, 32.532104],
                    ],
                },
                "legs": [
                    {"distance": 1000.0, "duration": 60.0},
                ],
            }],
        }

    def test_route_url_uses_the_same_configured_osrm_base_url(self):
        url = build_osrm_route_url(
            self.coordinates,
            base_url="https://osrm.example.test/",
        )
        self.assertTrue(url.startswith("https://osrm.example.test/route/v1/driving/"))

    def test_route_url_preserves_solver_order_and_allows_repeated_depot(self):
        coordinates = (
            self.coordinates[0],
            self.coordinates[1],
            self.coordinates[0],
        )
        url = build_osrm_route_url(coordinates)
        self.assertIn(
            "35.87075900,32.52090600;35.86617000,32.53210300;35.87075900,32.52090600",
            url,
        )
        self.assertIn("geometries=geojson", url)
        self.assertIn("overview=full", url)
        self.assertIn("steps=false", url)

    def test_route_response_is_reconciled_with_the_original_table_matrix(self):
        result = parse_osrm_route_response(
            self.payload,
            node_sequence=("D001", "N-C001"),
            coordinates=self.coordinates,
            matrix=self.matrix,
        )
        self.assertEqual(result["geometry"]["type"], "LineString")
        self.assertEqual(len(result["geometry"]["coordinates"]), 3)
        self.assertEqual(len(result["waypoints"]), 2)
        self.assertTrue(result["matrix_reconciliation"]["passed"])
        self.assertEqual(result["legs"][0]["from_node_id"], "D001")
        self.assertEqual(result["legs"][0]["to_node_id"], "N-C001")

    def test_route_api_call_uses_route_geometry_and_returns_precise_timing(self):
        with patch("src.road_route_geometry.request_json", return_value=self.payload) as request:
            result = build_osrm_route_geometry(
                ("D001", "N-C001"),
                {item.node_id: item for item in self.coordinates},
                self.matrix,
            )
        request.assert_called_once()
        self.assertIsInstance(result["request_duration_ms"], float)
        self.assertEqual(round(result["request_duration_ms"], 3), result["request_duration_ms"])

    def test_route_response_rejects_matrix_mismatch(self):
        payload = {
            **self.payload,
            "routes": [{
                **self.payload["routes"][0],
                "legs": [{"distance": 1400.0, "duration": 90.0}],
            }],
        }
        with self.assertRaises(RouteGeometryError) as context:
            parse_osrm_route_response(
                payload,
                node_sequence=("D001", "N-C001"),
                coordinates=self.coordinates,
                matrix=self.matrix,
            )
        self.assertEqual(context.exception.code, "route_matrix_reconciliation_failed")

    def test_route_response_rejects_waypoint_snap_over_100m(self):
        payload = {
            **self.payload,
            "waypoints": [
                self.payload["waypoints"][0],
                {**self.payload["waypoints"][1], "distance": 100.01},
            ],
        }
        with self.assertRaises(RouteGeometryError) as context:
            parse_osrm_route_response(
                payload,
                node_sequence=("D001", "N-C001"),
                coordinates=self.coordinates,
                matrix=self.matrix,
            )
        self.assertEqual(context.exception.code, "route_waypoint_snap_exceeded")

    def test_route_response_rejects_invalid_geojson(self):
        payload = {
            **self.payload,
            "routes": [{
                **self.payload["routes"][0],
                "geometry": {"type": "MultiLineString", "coordinates": []},
            }],
        }
        with self.assertRaises(RouteGeometryError):
            parse_osrm_route_response(
                payload,
                node_sequence=("D001", "N-C001"),
                coordinates=self.coordinates,
                matrix=self.matrix,
            )

    def test_route_response_rejects_totals_that_do_not_match_legs(self):
        payload = {
            **self.payload,
            "routes": [{
                **self.payload["routes"][0],
                "distance": 1200.0,
            }],
        }
        with self.assertRaises(RouteGeometryError):
            parse_osrm_route_response(
                payload,
                node_sequence=("D001", "N-C001"),
                coordinates=self.coordinates,
                matrix=self.matrix,
            )

    def test_route_response_rejects_missing_leg(self):
        payload = {
            **self.payload,
            "routes": [{**self.payload["routes"][0], "legs": []}],
        }
        with self.assertRaises(RouteGeometryError):
            parse_osrm_route_response(
                payload,
                node_sequence=("D001", "N-C001"),
                coordinates=self.coordinates,
                matrix=self.matrix,
            )

    def test_session_map_failure_isolated_from_validated_plans(self):
        route = SimpleNamespace(
            vehicle_id="V001",
            vehicle_code="V001",
            node_sequence=("D001", "N-C001"),
            served_container_ids=("SIM-C001",),
            distance_km=1.0,
            duration_minutes=6.0,
        )
        validation_route = SimpleNamespace(
            trip_count=1,
            reload_count=0,
            distance_km=1.0,
            duration_minutes=6.0,
            max_load_liters=Decimal("180"),
        )
        outcome = SimpleNamespace(
            valid=True,
            candidate=SimpleNamespace(matrix_source="osrm_driving", routes=(route,)),
            validation=SimpleNamespace(routes={"V001": validation_route}),
        )
        planning = SimpleNamespace(
            jobs=(SimpleNamespace(
                node_id="N-C001", code="C001", container_id="SIM-C001", pickup_liters=Decimal("180")
            ),),
            vehicles=(SimpleNamespace(code="V001", spec=SimpleNamespace(
                start_depot_id="D001", reload_depot_id="D001", end_depot_id="D001"
            )),),
            excluded_vehicles=(),
        )
        def artifact(kind):
            return SimpleNamespace(
                kind=kind,
                plan_id=f"{kind}-1",
                outcome=outcome,
                planning=planning,
                routing_matrix=self.matrix,
                routing_coordinates=self.coordinates,
            )
        session = SimpleNamespace(
            scenario_id="synthetic_vehicle_failure_osrm_v1",
            data_provenance="synthetic",
            collection_mode="simulation",
            fixture_sha256="b" * 64,
            routing_base_url=None,
            plans={"baseline": artifact("baseline"), "recovery": artifact("recovery")},
        )
        with patch(
            "src.road_route_geometry.request_json",
            side_effect=[self.payload, RuntimeError("simulated route provider outage")],
        ):
            result = build_session_route_map(session)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["reason_code"], "one_or_more_routes_unavailable")
        self.assertEqual(len(result["failed_routes"]), 1)

    def test_session_map_is_not_applicable_to_non_fixture_sessions(self):
        session = SimpleNamespace(
            scenario_id="synthetic_vehicle_failure_demo_v1",
            data_provenance="synthetic",
            collection_mode="simulation",
            fixture_sha256=None,
            plans={},
        )
        self.assertEqual(build_session_route_map(session)["status"], "not_applicable")

    def test_session_map_builds_baseline_and_recovery_from_captured_matrices(self):
        route = SimpleNamespace(
            vehicle_id="V001",
            vehicle_code="V001",
            node_sequence=("D001", "N-C001"),
            served_container_ids=("SIM-C001",),
            distance_km=1.0,
            duration_minutes=6.0,
        )
        validation_route = SimpleNamespace(
            trip_count=1,
            reload_count=0,
            distance_km=1.0,
            duration_minutes=6.0,
            max_load_liters=Decimal("180"),
        )
        candidate = SimpleNamespace(
            matrix_source="osrm_driving",
            routes=(route,),
        )
        outcome = SimpleNamespace(
            valid=True,
            candidate=candidate,
            validation=SimpleNamespace(routes={"V001": validation_route}),
        )
        job = SimpleNamespace(
            node_id="N-C001",
            code="C001",
            container_id="SIM-C001",
            pickup_liters=Decimal("180"),
        )
        vehicle = SimpleNamespace(
            code="V001",
            spec=SimpleNamespace(
                start_depot_id="D001",
                reload_depot_id="D001",
                end_depot_id="D001",
            ),
        )
        planning = SimpleNamespace(jobs=(job,), vehicles=(vehicle,), excluded_vehicles=())

        def artifact(kind, plan_id):
            return SimpleNamespace(
                kind=kind,
                plan_id=plan_id,
                outcome=outcome,
                planning=planning,
                routing_matrix=self.matrix,
                routing_coordinates=self.coordinates,
            )

        session = SimpleNamespace(
            scenario_id="synthetic_vehicle_failure_osrm_v1",
            data_provenance="synthetic",
            collection_mode="simulation",
            fixture_sha256="a" * 64,
            routing_base_url="https://osrm.example.test",
            plans={
                "baseline": artifact("baseline", "baseline-1"),
                "recovery": artifact("recovery", "recovery-1"),
            },
        )
        with patch("src.road_route_geometry.request_json", return_value=self.payload) as request:
            result = build_session_route_map(session)
        self.assertEqual(result["status"], "ready")
        self.assertTrue(result["matrix_reconciliation_passed"])
        self.assertEqual(result["plans"]["baseline"]["route_count"], 1)
        self.assertEqual(result["plans"]["recovery"]["route_count"], 1)
        self.assertEqual(request.call_count, 2)
        self.assertTrue(all(
            call.args[0].startswith("https://osrm.example.test/route/v1/driving/")
            for call in request.call_args_list
        ))
        waypoint = result["plans"]["recovery"]["routes"][0]["waypoints"][1]
        self.assertEqual(waypoint["kind"], "collection")
        self.assertEqual(waypoint["label"], "C001")
        self.assertEqual(waypoint["visit_number"], 1)


if __name__ == "__main__":
    unittest.main()
