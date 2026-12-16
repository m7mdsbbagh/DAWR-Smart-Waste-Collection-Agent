from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID

from src.dawr_domain import VehicleSpec
from src.collection_policy import (
    CollectionDecision,
    CollectionMode,
    CollectionReason,
    ContainerObservation,
)
from src.planning_input import (
    CollectionJob,
    PlanningInput,
    PlanningVehicle,
    build_planning_input,
)

from src.travel_matrix import NodeCoordinate, build_estimated_matrix
from src.road_matrix import RoadMatrix, RoadRoutingError

from src.planning_service import (
    PlanningSnapshot,
    capture_planning_snapshot,
    generate_plan_from_snapshot,
)


class PlanningSnapshotTests(TestCase):

    def setUp(self):

        self.now = datetime(
            2026, 1, 1, 12, 0,
            tzinfo=timezone.utc,
        )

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

        self.coordinates = (
            NodeCoordinate("A", 35.001, 31.001),
            NodeCoordinate("B", 35.002, 31.002),
            NodeCoordinate("D", 35.000, 31.000),
        )

    def _live_snapshot(self):
        container_id = UUID("00000000-0000-0000-0000-000000000101")
        observation = ContainerObservation(
            container_id=container_id,
            code="C001",
            node_id="A",
            capacity_liters=Decimal("1000"),
            threshold_percent=Decimal("80"),
            status="active",
            node_active=True,
            fill_percent=Decimal("90"),
            quality_status="valid",
            source="hardware",
            measured_at=self.now,
        )
        decision = CollectionDecision(
            observation=observation,
            reason=CollectionReason.COLLECTION_REQUIRED,
            mode=CollectionMode.LIVE,
            estimated_liters=Decimal("900"),
        )
        live_vehicle = PlanningVehicle(
            code=self.vehicle.code,
            spec=replace(self.vehicle.spec, capacity_liters=1000),
        )
        live_planning = PlanningInput(
            jobs=(CollectionJob(
                container_id=str(container_id),
                code="C001",
                node_id="A",
                pickup_liters=Decimal("900"),
                source="hardware",
            ),),
            vehicles=(live_vehicle,),
            excluded_vehicles=(),
            decisions=(decision,),
            collection_mode=CollectionMode.LIVE,
        )
        coordinates = (
            NodeCoordinate("A", 35.001, 31.001),
            NodeCoordinate("D", 35.000, 31.000),
        )
        return PlanningSnapshot(
            captured_at=self.now,
            planning=live_planning,
            coordinates=coordinates,
            isolation_level="repeatable read",
            read_only=True,
        )

    def mock_connection(self, mock_engine, read_only="on"):

        connection = MagicMock()

        mock_engine.connect.return_value.__enter__.return_value = (
            connection
        )

        connection.execution_options.return_value = connection

        connection.exec_driver_sql.return_value.one.return_value = (
            self.now,
            "repeatable read",
            read_only,
        )

        return connection

    def test_snapshot_uses_shared_connection(self):

        with patch(
            "src.database.engine"
        ) as mock_engine, patch(
            "src.planning_service.build_planning_input",
            return_value=self.planning,
        ) as build, patch(
            "src.planning_service.load_node_coordinates",
            return_value=self.coordinates,
        ) as load:

            connection = self.mock_connection(mock_engine)

            snapshot = capture_planning_snapshot()

            mock_engine.connect.assert_called_once()

            connection.execution_options.assert_called_once_with(
                isolation_level="REPEATABLE READ"
            )

            connection.begin.assert_called_once()

            connection.exec_driver_sql.assert_any_call(
                "SET TRANSACTION READ ONLY"
            )

            build.assert_called_once_with(
                connection=connection,
                now=self.now,
                collection_mode=CollectionMode.SIMULATION,
            )

            load.assert_called_once_with(
                ("A", "B", "D"),
                connection=connection,
            )

            self.assertEqual(snapshot.captured_at, self.now)
            self.assertEqual(snapshot.coordinates, self.coordinates)
            self.assertTrue(snapshot.read_only)

            mock_engine.connect.return_value.__exit__.assert_called_once()

    def test_non_read_only_snapshot_is_rejected(self):

        with patch(
            "src.database.engine"
        ) as mock_engine, patch(
            "src.planning_service.build_planning_input"
        ) as build:

            self.mock_connection(
                mock_engine,
                read_only="off",
            )

            with self.assertRaises(RuntimeError):
                capture_planning_snapshot()

            build.assert_not_called()

    def test_planning_input_forwards_connection(self):

        connection = MagicMock()

        with patch(
            "src.collection_intelligence.get_collection_decisions",
            return_value=(),
        ) as decisions, patch(
            "src.planning_input.load_planning_vehicles",
            return_value=((self.vehicle,), ()),
        ) as vehicles:

            build_planning_input(
                connection=connection,
                now=self.now,
            )

            decisions.assert_called_once_with(
                connection=connection,
                now=self.now,
                mode=CollectionMode.SIMULATION,
            )

            vehicles.assert_called_once_with(
                connection=connection
            )

    def test_snapshot_can_plan_without_database(self):

        snapshot = PlanningSnapshot(
            captured_at=self.now,
            planning=self.planning,
            coordinates=self.coordinates,
            isolation_level="repeatable read",
            read_only=True,
        )

        with patch(
            "src.database.engine.connect",
            side_effect=AssertionError("Unexpected database access"),
        ), patch(
            "src.planning_service.load_node_coordinates",
            side_effect=AssertionError("Unexpected coordinate reload"),
        ):

            outcome = generate_plan_from_snapshot(snapshot, routing_mode="offline_estimated")

        self.assertTrue(
            outcome.valid,
            outcome.reasons,
        )

        self.assertEqual(outcome.solver, "exact_reference")
        self.assertTrue(outcome.optimality_proven)

        self.assertEqual(
            len(outcome.candidate.routes[0].trip_loads_liters),
            2,
        )

    def test_snapshot_uses_osrm_matrix_when_selected(self):

        snapshot = PlanningSnapshot(
            captured_at=self.now,
            planning=self.planning,
            coordinates=self.coordinates,
            isolation_level="repeatable read",
            read_only=True,
        )

        estimated_costs = build_estimated_matrix(self.coordinates)
        osrm_matrix = RoadMatrix(
            node_ids=estimated_costs.node_ids,
            costs=estimated_costs.costs,
            snap_distances_meters={
                node.node_id: 1.0
                for node in self.coordinates
            },
        )

        with patch(
            "src.database.engine.connect",
            side_effect=AssertionError("Unexpected database access"),
        ), patch(
            "src.planning_service.load_node_coordinates",
            side_effect=AssertionError("Unexpected coordinate reload"),
        ), patch(
            "src.planning_service.build_routing_matrix",
            return_value=osrm_matrix,
        ) as build_matrix:

            outcome = generate_plan_from_snapshot(
                snapshot,
                routing_mode="osrm_driving",
            )

        build_matrix.assert_called_once_with(
            self.coordinates,
            mode="osrm_driving",
        )
        self.assertTrue(outcome.valid, outcome.reasons)
        self.assertEqual(outcome.candidate.matrix_source, "osrm_driving")
        self.assertTrue(outcome.validation.valid)

    def test_live_snapshot_without_jobs_does_not_require_osrm_endpoint(self):
        empty_live_planning = PlanningInput(
            jobs=(),
            vehicles=(self.vehicle,),
            excluded_vehicles=(),
            decisions=(),
            collection_mode=CollectionMode.LIVE,
        )
        snapshot = PlanningSnapshot(
            captured_at=self.now,
            planning=empty_live_planning,
            coordinates=(),
            isolation_level="repeatable read",
            read_only=True,
        )

        with patch.dict("os.environ", {}, clear=True), patch(
            "src.planning_service.build_routing_matrix",
            side_effect=AssertionError("No route matrix is needed without jobs"),
        ) as build_matrix:
            outcome = generate_plan_from_snapshot(
                snapshot,
                routing_mode="osrm_driving",
            )

        self.assertEqual(outcome.status, "no_collection_required")
        build_matrix.assert_not_called()

    def test_live_snapshot_requires_dedicated_osrm_endpoint_before_network(self):
        snapshot = self._live_snapshot()

        with patch.dict(
            "os.environ",
            {"DAWR_OSRM_URL": "https://router.project-osrm.org"},
            clear=True,
        ), patch(
            "src.planning_service.build_routing_matrix",
            side_effect=AssertionError("Routing must be blocked before network use"),
        ) as build_matrix:
            with self.assertRaisesRegex(ValueError, "DAWR_LIVE_OSRM_URL"):
                generate_plan_from_snapshot(
                    snapshot,
                    routing_mode="osrm_driving",
                )

        build_matrix.assert_not_called()

    def test_live_snapshot_rejects_public_osrm_endpoint_before_network(self):
        snapshot = self._live_snapshot()

        with patch.dict(
            "os.environ",
            {"DAWR_LIVE_OSRM_URL": "https://router.project-osrm.org"},
            clear=True,
        ), patch(
            "src.planning_service.build_routing_matrix",
            side_effect=AssertionError("Routing must be blocked before network use"),
        ) as build_matrix:
            with self.assertRaisesRegex(ValueError, "public project-osrm.org"):
                generate_plan_from_snapshot(
                    snapshot,
                    routing_mode="osrm_driving",
                )

        build_matrix.assert_not_called()

    def test_live_snapshot_uses_dedicated_osrm_endpoint_not_generic_setting(self):
        snapshot = self._live_snapshot()
        estimated_costs = build_estimated_matrix(snapshot.coordinates)
        osrm_matrix = RoadMatrix(
            node_ids=estimated_costs.node_ids,
            costs=estimated_costs.costs,
            snap_distances_meters={
                node.node_id: 1.0 for node in snapshot.coordinates
            },
        )

        with patch.dict(
            "os.environ",
            {
                "DAWR_LIVE_OSRM_URL": "http://127.0.0.1:5000",
                "DAWR_OSRM_URL": "https://router.project-osrm.org",
            },
            clear=True,
        ), patch(
            "src.planning_service.build_routing_matrix",
            return_value=osrm_matrix,
        ) as build_matrix:
            outcome = generate_plan_from_snapshot(
                snapshot,
                routing_mode="osrm_driving",
            )

        build_matrix.assert_called_once_with(
            snapshot.coordinates,
            mode="osrm_driving",
            osrm_base_url="http://127.0.0.1:5000",
        )
        self.assertTrue(outcome.valid, outcome.reasons)
        self.assertEqual(outcome.candidate.matrix_source, "osrm_driving")

    def test_osrm_failure_stops_without_offline_fallback(self):

        snapshot = PlanningSnapshot(
            captured_at=self.now,
            planning=self.planning,
            coordinates=self.coordinates,
            isolation_level="repeatable read",
            read_only=True,
        )

        with patch(
            "src.planning_service.build_routing_matrix",
            side_effect=RoadRoutingError("OSRM unavailable"),
        ), patch(
            "src.planning_service.build_estimated_matrix",
        ) as estimated_builder:

            outcome = generate_plan_from_snapshot(
                snapshot,
                routing_mode="osrm_driving",
            )

        self.assertEqual(outcome.status, "routing_failed")
        self.assertFalse(outcome.valid)
        self.assertIn("OSRM unavailable", outcome.reasons[0])
        estimated_builder.assert_not_called()

    def test_snapshot_passes_explicit_live_mode(self):
        live_planning = replace(
            self.planning,
            jobs=(),
            collection_mode=CollectionMode.LIVE,
        )
        with patch("src.database.engine") as mock_engine, patch(
            "src.planning_service.build_planning_input",
            return_value=live_planning,
        ) as build, patch(
            "src.planning_service.load_node_coordinates",
            return_value=(),
        ):
            connection = self.mock_connection(mock_engine)
            snapshot = capture_planning_snapshot(
                collection_mode=CollectionMode.LIVE,
            )

            build.assert_called_once_with(
                connection=connection,
                now=self.now,
                collection_mode=CollectionMode.LIVE,
            )
            self.assertEqual(
                snapshot.planning.collection_mode,
                CollectionMode.LIVE,
            )

