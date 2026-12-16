from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse
from unittest import TestCase
from unittest.mock import patch

from src.weather_provider import (
    WeatherProviderError,
    fetch_open_meteo_forecast,
)


class _FakeResponse:
    def __init__(self, payload: dict):
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self, limit: int) -> bytes:
        return self.body[:limit]


def _payload() -> dict:
    return {
        "current": {
            "time": "2026-12-06T14:00",
            "temperature_2m": 18.5,
            "relative_humidity_2m": 42,
            "precipitation": 0.0,
            "weather_code": 2,
            "wind_speed_10m": 11.2,
        },
        "current_units": {
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "precipitation": "mm",
            "wind_speed_10m": "km/h",
        },
        "hourly": {
            "time": [
                "2026-12-06T15:00", "2026-12-06T16:00", "2026-12-06T17:00",
                "2026-12-06T18:00", "2026-12-06T19:00", "2026-12-06T20:00",
            ],
            "precipitation_probability": [0, 10, 20, 30, 40, 50],
            "precipitation": [0, 0, 0.1, 0.2, 0.3, 0.4],
        },
    }


class OpenMeteoProviderTests(TestCase):
    def test_returns_normalized_current_and_six_hour_context(self):
        with patch("src.weather_provider.urlopen", return_value=_FakeResponse(_payload())) as request:
            result = fetch_open_meteo_forecast(31.0, 35.08)

        self.assertEqual(result["provider"], "Open-Meteo Forecast API")
        self.assertEqual(result["location_scope"], "synthetic_scenario_centroid")
        self.assertEqual(result["current"]["temperature_c"], 18.5)
        self.assertEqual(
            result["next_six_hours"]["maximum_precipitation_probability_percent"], 50.0
        )
        self.assertEqual(result["next_six_hours"]["total_precipitation_mm"], 1.0)
        self.assertEqual(result["operational_effect"], "context_only_no_solver_or_policy_effect")
        url = urlparse(request.call_args.args[0].full_url)
        query = parse_qs(url.query)
        self.assertEqual(url.netloc, "api.open-meteo.com")
        self.assertEqual(query["latitude"], ["31.000000"])
        self.assertEqual(query["longitude"], ["35.080000"])
        self.assertEqual(query["timezone"], ["UTC"])

    def test_rejects_invalid_coordinates_before_network_call(self):
        with patch("src.weather_provider.urlopen") as request:
            with self.assertRaises(ValueError):
                fetch_open_meteo_forecast(float("nan"), 35.0)
        request.assert_not_called()

    def test_rejects_invalid_wmo_code(self):
        payload = _payload()
        payload["current"]["weather_code"] = 999
        with patch("src.weather_provider.urlopen", return_value=_FakeResponse(payload)):
            with self.assertRaises(WeatherProviderError):
                fetch_open_meteo_forecast(31.0, 35.08)

    def test_rejects_inconsistent_hourly_arrays(self):
        payload = _payload()
        payload["hourly"]["precipitation"].pop()
        with patch("src.weather_provider.urlopen", return_value=_FakeResponse(payload)):
            with self.assertRaises(WeatherProviderError):
                fetch_open_meteo_forecast(31.0, 35.08)

    def test_rejects_oversized_response(self):
        class OversizedResponse(_FakeResponse):
            def read(self, limit: int) -> bytes:
                return b"x" * limit

        with patch("src.weather_provider.urlopen", return_value=OversizedResponse({})):
            with self.assertRaises(WeatherProviderError):
                fetch_open_meteo_forecast(31.0, 35.08)

    def test_rejects_non_finite_current_weather_values(self):
        payload = _payload()
        payload["current"]["wind_speed_10m"] = float("inf")
        with patch("src.weather_provider.urlopen", return_value=_FakeResponse(payload)):
            with self.assertRaises(WeatherProviderError):
                fetch_open_meteo_forecast(31.0, 35.08)
