"""Open-Meteo weather context for DAWR's synthetic planning demonstration.

Only synthetic scenario coordinates are sent to the public API. Weather is
context-only in this MVP: it does not modify route costs, solver objectives,
hard constraints, collection eligibility, or independent validation.
"""

from __future__ import annotations

import json
from math import isfinite
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
DEFAULT_TIMEOUT_SECONDS = 8.0
MAX_RESPONSE_BYTES = 256_000


class WeatherProviderError(RuntimeError):
    """Raised when Open-Meteo cannot return a valid weather response."""


def _valid_coordinate(value: object, *, minimum: float, maximum: float) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(float(value))
        and minimum <= float(value) <= maximum
    )


def _finite_number(value: object, *, minimum: float | None = None,
                   maximum: float | None = None) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise WeatherProviderError("Open-Meteo returned a non-numeric weather value.")
    result = float(value)
    if not isfinite(result):
        raise WeatherProviderError("Open-Meteo returned a non-finite weather value.")
    if minimum is not None and result < minimum:
        raise WeatherProviderError("Open-Meteo returned a weather value below its valid range.")
    if maximum is not None and result > maximum:
        raise WeatherProviderError("Open-Meteo returned a weather value above its valid range.")
    return result


def fetch_open_meteo_forecast(
    latitude: float,
    longitude: float,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Fetch current weather and the next six hourly precipitation samples.

    The caller is responsible for ensuring the coordinates belong to the
    synthetic demo scenario. No live bin, driver, or vehicle coordinates are
    accepted by the Agent tool boundary.
    """
    if not _valid_coordinate(latitude, minimum=-90, maximum=90):
        raise ValueError("Latitude must be a finite WGS84 coordinate.")
    if not _valid_coordinate(longitude, minimum=-180, maximum=180):
        raise ValueError("Longitude must be a finite WGS84 coordinate.")
    if (
        not isinstance(timeout_seconds, (int, float))
        or isinstance(timeout_seconds, bool)
        or not isfinite(float(timeout_seconds))
        or timeout_seconds <= 0
        or timeout_seconds > 30
    ):
        raise ValueError("Weather request timeout must be between 0 and 30 seconds.")

    query = urlencode({
        "latitude": f"{float(latitude):.6f}",
        "longitude": f"{float(longitude):.6f}",
        "current": (
            "temperature_2m,relative_humidity_2m,precipitation,"
            "weather_code,wind_speed_10m"
        ),
        "hourly": "precipitation_probability,precipitation",
        "forecast_hours": "6",
        "timezone": "UTC",
    })
    request = Request(
        f"{OPEN_METEO_FORECAST_URL}?{query}",
        headers={
            "User-Agent": "DAWR-Phase2-Demonstrator/1.0",
            "Accept": "application/json",
        },
    )

    try:
        with urlopen(request, timeout=float(timeout_seconds)) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise WeatherProviderError("Open-Meteo response exceeded the size limit.")
        payload = json.loads(body)
    except WeatherProviderError:
        raise
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        raise WeatherProviderError(
            f"Open-Meteo request failed ({type(exc).__name__})."
        ) from exc

    if not isinstance(payload, dict) or payload.get("error") is True:
        raise WeatherProviderError("Open-Meteo returned an invalid forecast response.")

    current = payload.get("current")
    hourly = payload.get("hourly")
    units = payload.get("current_units")
    if not isinstance(current, dict) or not isinstance(hourly, dict) or not isinstance(units, dict):
        raise WeatherProviderError("Open-Meteo response is missing current or hourly weather data.")

    weather_code = current.get("weather_code")
    if (
        not isinstance(weather_code, int)
        or isinstance(weather_code, bool)
        or not 0 <= weather_code <= 99
    ):
        raise WeatherProviderError("Open-Meteo returned an invalid WMO weather code.")

    times = hourly.get("time")
    probabilities = hourly.get("precipitation_probability")
    precipitation = hourly.get("precipitation")
    if not all(isinstance(value, list) for value in (times, probabilities, precipitation)):
        raise WeatherProviderError("Open-Meteo returned an invalid hourly forecast.")
    if not times or len(times) != len(probabilities) or len(times) != len(precipitation):
        raise WeatherProviderError("Open-Meteo hourly forecast arrays are inconsistent.")

    next_hours = min(6, len(times))
    probability_values = [
        _finite_number(value, minimum=0, maximum=100)
        for value in probabilities[:next_hours]
    ]
    precipitation_values = [
        _finite_number(value, minimum=0)
        for value in precipitation[:next_hours]
    ]

    return {
        "provider": "Open-Meteo Forecast API",
        "location_scope": "synthetic_scenario_centroid",
        "latitude": round(float(latitude), 6),
        "longitude": round(float(longitude), 6),
        "current": {
            "time": current.get("time"),
            "temperature_c": _finite_number(current.get("temperature_2m")),
            "relative_humidity_percent": _finite_number(
                current.get("relative_humidity_2m"), minimum=0, maximum=100
            ),
            "precipitation_mm": _finite_number(current.get("precipitation"), minimum=0),
            "weather_code": weather_code,
            "wind_speed_kmh": _finite_number(current.get("wind_speed_10m"), minimum=0),
        },
        "next_six_hours": {
            "sample_count": next_hours,
            "times_utc": list(times[:next_hours]),
            "maximum_precipitation_probability_percent": max(probability_values),
            "total_precipitation_mm": round(sum(precipitation_values), 3),
        },
        "units": {
            "temperature": units.get("temperature_2m", "°C"),
            "humidity": units.get("relative_humidity_2m", "%"),
            "precipitation": units.get("precipitation", "mm"),
            "wind_speed": units.get("wind_speed_10m", "km/h"),
        },
        "attribution": "Weather data by Open-Meteo.com (CC BY 4.0)",
        "operational_effect": "context_only_no_solver_or_policy_effect",
    }
