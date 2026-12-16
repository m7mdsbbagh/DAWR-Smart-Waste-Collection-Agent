import os
from unittest import TestCase
from unittest.mock import patch

from src.road_matrix import RoadRoutingError, RoadMatrix
from src.routing_provider import (
    DEFAULT_ROUTING_MODE,
    LIVE_OSRM_BASE_URL_ENV,
    ROUTING_MODE_ENV,
    build_routing_matrix,
    resolve_live_osrm_base_url,
    resolve_routing_mode,
)
from src.travel_matrix import NodeCoordinate


class RoutingProviderTests(TestCase):

    def setUp(self):
        self.coordinates = (
            NodeCoordinate("A", 35.0, 31.0),
            NodeCoordinate("B", 35.1, 31.1),
        )

    def test_default_mode_is_offline_estimated(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                resolve_routing_mode(),
                DEFAULT_ROUTING_MODE,
            )
            self.assertEqual(DEFAULT_ROUTING_MODE, "offline_estimated")

    def test_environment_selects_osrm(self):
        with patch.dict(os.environ, {ROUTING_MODE_ENV: "osrm_driving"}):
            self.assertEqual(resolve_routing_mode(), "osrm_driving")

    def test_live_osrm_requires_dedicated_endpoint(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, LIVE_OSRM_BASE_URL_ENV):
                resolve_live_osrm_base_url()

    def test_live_osrm_rejects_public_project_osrm_endpoint(self):
        with patch.dict(
            os.environ,
            {LIVE_OSRM_BASE_URL_ENV: "https://router.project-osrm.org"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "public project-osrm.org"):
                resolve_live_osrm_base_url()

    def test_live_osrm_requires_https_for_remote_endpoint(self):
        with patch.dict(
            os.environ,
            {LIVE_OSRM_BASE_URL_ENV: "http://osrm.example.test"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "must use HTTPS"):
                resolve_live_osrm_base_url()

    def test_live_osrm_accepts_remote_https_endpoint(self):
        with patch.dict(
            os.environ,
            {LIVE_OSRM_BASE_URL_ENV: "https://osrm.internal.example/routing"},
            clear=True,
        ):
            self.assertEqual(
                resolve_live_osrm_base_url(),
                "https://osrm.internal.example/routing",
            )

    @patch("src.routing_provider.build_road_matrix")
    def test_generic_osrm_mode_keeps_its_existing_default(self, road_builder):
        with patch.dict(os.environ, {}, clear=True):
            build_routing_matrix(self.coordinates, mode="osrm_driving")

        self.assertEqual(
            road_builder.call_args.kwargs["base_url"],
            "https://router.project-osrm.org",
        )

    def test_live_osrm_rejects_url_credentials(self):
        with patch.dict(
            os.environ,
            {LIVE_OSRM_BASE_URL_ENV: "https://user:pass@osrm.internal.example"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "without credentials"):
                resolve_live_osrm_base_url()

    def test_live_osrm_accepts_loopback_http(self):
        with patch.dict(
            os.environ,
            {LIVE_OSRM_BASE_URL_ENV: "http://127.0.0.1:5000/"},
            clear=True,
        ):
            self.assertEqual(
                resolve_live_osrm_base_url(),
                "http://127.0.0.1:5000",
            )

    def test_invalid_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve_routing_mode("automatic_fallback")

    @patch("src.routing_provider.build_estimated_matrix")
    @patch("src.routing_provider.build_road_matrix")
    def test_offline_mode_uses_estimated_provider_only(
        self,
        road_builder,
        estimated_builder,
    ):
        expected = object()
        estimated_builder.return_value = expected

        actual = build_routing_matrix(
            self.coordinates,
            mode="offline_estimated",
        )

        self.assertIs(actual, expected)
        estimated_builder.assert_called_once_with(self.coordinates)
        road_builder.assert_not_called()

    @patch("src.routing_provider.build_estimated_matrix")
    @patch("src.routing_provider.build_road_matrix")
    def test_osrm_mode_uses_road_provider_only(
        self,
        road_builder,
        estimated_builder,
    ):
        expected = RoadMatrix(
            node_ids=("A", "B"),
            costs={},
            snap_distances_meters={"A": 1.0, "B": 1.0},
        )
        road_builder.return_value = expected

        actual = build_routing_matrix(
            self.coordinates,
            mode="osrm_driving",
            osrm_base_url="https://osrm.example.test",
        )

        self.assertIs(actual, expected)
        road_builder.assert_called_once()
        self.assertEqual(
            road_builder.call_args.kwargs["base_url"],
            "https://osrm.example.test",
        )
        estimated_builder.assert_not_called()

    @patch("src.routing_provider.build_estimated_matrix")
    @patch(
        "src.routing_provider.build_road_matrix",
        side_effect=RoadRoutingError("OSRM unavailable"),
    )
    def test_osrm_failure_is_not_replaced_by_estimates(
        self,
        road_builder,
        estimated_builder,
    ):
        with self.assertRaisesRegex(RoadRoutingError, "OSRM unavailable"):
            build_routing_matrix(
                self.coordinates,
                mode="osrm_driving",
            )

        road_builder.assert_called_once()
        estimated_builder.assert_not_called()


if __name__ == "__main__":
    import unittest

    unittest.main()
