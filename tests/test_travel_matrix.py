from decimal import Decimal
from unittest import TestCase

from src.dawr_domain import VehicleSpec

from src.planning_input import (
    CollectionJob,
    PlanningInput,
    PlanningVehicle,
)

from src.travel_matrix import (
    NodeCoordinate,
    haversine_km,
    required_node_ids,
    build_estimated_matrix,
)


class TravelMatrixTests(TestCase):

    def setUp(self):

        self.a = NodeCoordinate("A", 0, 0)
        self.b = NodeCoordinate("B", 1, 0)
        self.c = NodeCoordinate("C", 1, 1)

        self.coordinates = (
            self.a,
            self.b,
            self.c,
        )

    def test_same_location_distance(self):

        self.assertEqual(
            haversine_km(self.a, self.a),
            0,
        )

    def test_known_geographic_distance(self):

        self.assertAlmostEqual(
            haversine_km(self.a, self.b),
            111.195,
            places=2,
        )

    def test_distance_symmetry(self):

        self.assertAlmostEqual(
            haversine_km(self.a, self.b),
            haversine_km(self.b, self.a),
        )

    def test_invalid_coordinates(self):

        for longitude, latitude in (
            (181, 0),
            (0, 91),
            (float("nan"), 0),
            (0, float("inf")),
        ):

            with self.subTest(
                longitude=longitude,
                latitude=latitude,
            ):

                with self.assertRaises(ValueError):

                    NodeCoordinate(
                        "INVALID",
                        longitude,
                        latitude,
                    )

    def test_invalid_matrix_settings(self):

        for settings in (
            {"detour_factor": 0.5},
            {"detour_factor": float("nan")},
            {"average_speed_kmh": 0},
            {"average_speed_kmh": -10},
            {"average_speed_kmh": float("inf")},
        ):

            with self.subTest(settings=settings):

                with self.assertRaises(ValueError):

                    build_estimated_matrix(
                        self.coordinates,
                        **settings,
                    )

    def test_complete_matrix(self):

        matrix = build_estimated_matrix(
            self.coordinates
        )

        self.assertEqual(len(matrix.node_ids), 3)
        self.assertEqual(len(matrix.costs), 9)

        self.assertEqual(
            matrix.source,
            "offline_estimated",
        )

        for origin in matrix.node_ids:

            for destination in matrix.node_ids:

                cost = matrix.get_cost(
                    origin,
                    destination,
                )

                self.assertGreaterEqual(
                    cost.distance_km,
                    0,
                )

                self.assertGreaterEqual(
                    cost.duration_minutes,
                    0,
                )

                if origin == destination:

                    self.assertEqual(cost.distance_km, 0)

                    self.assertEqual(
                        cost.duration_minutes,
                        0,
                    )

    def test_distance_and_duration_model(self):

        matrix = build_estimated_matrix(
            self.coordinates,
            detour_factor=1.3,
            average_speed_kmh=25,
        )

        expected_distance = (
            haversine_km(self.a, self.b) * 1.3
        )

        expected_duration = (
            expected_distance / 25 * 60
        )

        cost = matrix.get_cost("A", "B")

        self.assertAlmostEqual(
            cost.distance_km,
            expected_distance,
        )

        self.assertAlmostEqual(
            cost.duration_minutes,
            expected_duration,
        )

    def test_duplicate_node_ids(self):

        with self.assertRaises(ValueError):

            build_estimated_matrix(
                (self.a, self.a)
            )

    def test_empty_coordinates(self):

        with self.assertRaises(ValueError):

            build_estimated_matrix(())

    def test_required_nodes_include_all_depots(self):

        planning = PlanningInput(
            jobs=(
                CollectionJob(
                    container_id="C001",
                    code="C001",
                    node_id="CONTAINER-1",
                    pickup_liters=Decimal("270"),
                ),
            ),
            vehicles=(
                PlanningVehicle(
                    code="V001",
                    spec=VehicleSpec(
                        vehicle_id="V001",
                        capacity_liters=600,
                        max_reloads=1,
                        shift_limit_minutes=480,
                        start_depot_id="START",
                        reload_depot_id="RELOAD",
                        end_depot_id="END",
                    ),
                ),
            ),
            excluded_vehicles=(),
            decisions=(),
        )

        self.assertEqual(
            set(required_node_ids(planning)),
            {
                "CONTAINER-1",
                "START",
                "RELOAD",
                "END",
            },
        )
