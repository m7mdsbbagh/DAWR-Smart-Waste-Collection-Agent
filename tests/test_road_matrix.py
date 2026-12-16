from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from src.dawr_domain import NodeCoordinate

from src.road_matrix import (
    RoadRoutingError,
    build_osrm_url,
    build_road_matrix,
    parse_osrm_response,
)


class RoadMatrixTests(TestCase):

    def setUp(self):

        self.coordinates = (
            NodeCoordinate("A", 35.0, 31.0),
            NodeCoordinate("B", 35.1, 31.1),
        )

        self.payload = {
            "code": "Ok",
            "distances": [
                [0, 1200],
                [1800, 0],
            ],
            "durations": [
                [0, 120],
                [180, 0],
            ],
            "sources": [
                {"distance": 5},
                {"distance": 10},
            ],
            "destinations": [
                {"distance": 5},
                {"distance": 10},
            ],
        }

    def test_module_import_does_not_require_database_configuration(self):
        project_root = Path(__file__).resolve().parents[1]
        environment = os.environ.copy()

        for name in (
            "DB_NAME",
            "DB_SCHEMA",
            "DB_APP_USER",
            "DB_APP_PASSWORD",
            "DB_HOST",
            "DB_PORT",
        ):
            environment.pop(name, None)

        environment["PYTHON_DOTENV_DISABLED"] = "true"

        result = subprocess.run(
            [sys.executable, "-c", "import src.road_matrix"],
            cwd=project_root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

        self.assertEqual(
            result.returncode,
            0,
            msg=result.stderr or result.stdout,
        )

    def test_coordinate_order(self):

        url = build_osrm_url(self.coordinates)

        self.assertIn(
            "35.00000000,31.00000000;"
            "35.10000000,31.10000000",
            url,
        )

        self.assertIn(
            "annotations=duration,distance",
            url,
        )

    def test_distance_and_duration_conversion(self):

        matrix = parse_osrm_response(
            self.payload,
            self.coordinates,
        )

        cost = matrix.get_cost("A", "B")

        self.assertEqual(cost.distance_km, 1.2)
        self.assertEqual(cost.duration_minutes, 2)

        self.assertEqual(
            matrix.source,
            "osrm_driving",
        )

    def test_asymmetric_costs_are_preserved(self):

        matrix = parse_osrm_response(
            self.payload,
            self.coordinates,
        )

        self.assertEqual(
            matrix.get_cost("A", "B").distance_km,
            1.2,
        )

        self.assertEqual(
            matrix.get_cost("B", "A").distance_km,
            1.8,
        )

    def test_fractional_minutes_are_preserved(self):

        payload = deepcopy(self.payload)
        payload["durations"][0][1] = 90

        matrix = parse_osrm_response(
            payload,
            self.coordinates,
        )

        self.assertEqual(
            matrix.get_cost("A", "B").duration_minutes,
            1.5,
        )

    def test_unreachable_node_rejected(self):

        payload = deepcopy(self.payload)
        payload["distances"][0][1] = None

        with self.assertRaises(RoadRoutingError):

            parse_osrm_response(
                payload,
                self.coordinates,
            )

    def test_invalid_matrix_shape_rejected(self):

        payload = deepcopy(self.payload)
        payload["durations"] = [[0]]

        with self.assertRaises(RoadRoutingError):

            parse_osrm_response(
                payload,
                self.coordinates,
            )

    def test_excessive_snap_distance_rejected(self):

        payload = deepcopy(self.payload)
        payload["sources"][1]["distance"] = 500

        with self.assertRaises(RoadRoutingError):

            parse_osrm_response(
                payload,
                self.coordinates,
            )

    def test_fallback_cells_rejected(self):

        payload = deepcopy(self.payload)
        payload["fallback_speed_cells"] = [[0, 1]]

        with self.assertRaises(RoadRoutingError):

            parse_osrm_response(
                payload,
                self.coordinates,
            )

    def test_osrm_error_response_rejected(self):

        with self.assertRaises(RoadRoutingError):

            parse_osrm_response(
                {
                    "code": "NoTable",
                    "message": "No route found",
                },
                self.coordinates,
            )

    def test_invalid_numeric_values_rejected(self):

        for value in (
            -1,
            float("nan"),
            float("inf"),
            True,
        ):

            with self.subTest(value=value):

                payload = deepcopy(self.payload)
                payload["durations"][0][1] = value

                with self.assertRaises(RoadRoutingError):

                    parse_osrm_response(
                        payload,
                        self.coordinates,
                    )

    def test_provider_uses_one_request(self):

        with patch(
            "src.road_matrix.request_json",
            return_value=self.payload,
        ) as request:

            matrix = build_road_matrix(
                self.coordinates
            )

            request.assert_called_once()

            self.assertEqual(len(matrix.costs), 4)

    def test_provider_failure_is_not_hidden(self):

        with patch(
            "src.road_matrix.request_json",
            side_effect=RoadRoutingError(
                "Service unavailable"
            ),
        ):

            with self.assertRaises(RoadRoutingError):

                build_road_matrix(
                    self.coordinates
                )
