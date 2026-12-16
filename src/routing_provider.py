from __future__ import annotations

import ipaddress
import os
from typing import Literal, cast
from urllib.parse import urlsplit

from src.road_matrix import (
    DEFAULT_MAX_SNAP_METERS,
    DEFAULT_OSRM_URL,
    DEFAULT_TIMEOUT_SECONDS,
    build_road_matrix,
)
from src.travel_matrix import (
    NodeCoordinate,
    TravelMatrixLike,
    build_estimated_matrix,
)


RoutingMode = Literal["offline_estimated", "osrm_driving"]

ROUTING_MODE_ENV = "DAWR_ROUTING_MODE"
OSRM_BASE_URL_ENV = "DAWR_OSRM_URL"
LIVE_OSRM_BASE_URL_ENV = "DAWR_LIVE_OSRM_URL"
DEFAULT_ROUTING_MODE: RoutingMode = "offline_estimated"


def resolve_live_osrm_base_url() -> str:
    """Return an explicitly trusted OSRM endpoint for LIVE coordinates.

    LIVE snapshots must never fall through to the public demo server or the
    generic DAWR_OSRM_URL setting. Local loopback HTTP is allowed; remote
    endpoints must use HTTPS. The operator remains responsible for ensuring
    that the configured remote endpoint is under their control.
    """
    configured = os.getenv(LIVE_OSRM_BASE_URL_ENV)
    if not isinstance(configured, str) or not configured.strip():
        raise ValueError(
            f"LIVE osrm_driving requires {LIVE_OSRM_BASE_URL_ENV} to point "
            "to an OSRM endpoint controlled by the operator; public defaults "
            "are not permitted for LIVE coordinates"
        )

    configured = configured.strip()
    if any(character.isspace() for character in configured):
        raise ValueError(f"Invalid {LIVE_OSRM_BASE_URL_ENV} URL")

    try:
        parsed = urlsplit(configured)
        hostname = parsed.hostname
        # Accessing .port also validates malformed port values.
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid {LIVE_OSRM_BASE_URL_ENV} URL") from exc

    if (
        parsed.scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            f"{LIVE_OSRM_BASE_URL_ENV} must be an HTTP(S) base URL "
            "without credentials, query, or fragment"
        )

    normalized_host = hostname.lower().rstrip(".")
    if (
        normalized_host == "router.project-osrm.org"
        or normalized_host.endswith(".project-osrm.org")
    ):
        raise ValueError(
            "The public project-osrm.org demo endpoint is not permitted "
            "for LIVE coordinates; configure an operator-controlled OSRM server"
        )

    try:
        is_loopback = ipaddress.ip_address(normalized_host).is_loopback
    except ValueError:
        is_loopback = normalized_host == "localhost"

    if parsed.scheme != "https" and not is_loopback:
        raise ValueError(
            f"Remote {LIVE_OSRM_BASE_URL_ENV} endpoints must use HTTPS"
        )

    return configured.rstrip("/")


def resolve_routing_mode(mode: str | None = None) -> RoutingMode:
    """Resolve a configured routing mode; invalid values fail explicitly."""
    selected = (
        os.getenv(ROUTING_MODE_ENV, DEFAULT_ROUTING_MODE)
        if mode is None
        else mode
    )

    if not isinstance(selected, str):
        raise ValueError("Routing mode must be a string")

    normalized = selected.strip().lower()

    if normalized not in {"offline_estimated", "osrm_driving"}:
        raise ValueError(
            f"Unsupported routing mode {selected!r}. "
            "Use 'offline_estimated' or 'osrm_driving'."
        )

    return cast(RoutingMode, normalized)


def build_routing_matrix(
    coordinates: tuple[NodeCoordinate, ...],
    *,
    mode: str | None = None,
    osrm_base_url: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_snap_meters: float = DEFAULT_MAX_SNAP_METERS,
) -> TravelMatrixLike:
    """Build the selected matrix. OSRM errors are never hidden by estimates."""
    selected_mode = resolve_routing_mode(mode)

    if selected_mode == "offline_estimated":
        return build_estimated_matrix(coordinates)

    base_url = (
        osrm_base_url
        or os.getenv(OSRM_BASE_URL_ENV)
        or DEFAULT_OSRM_URL
    )

    return build_road_matrix(
        coordinates,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        max_snap_meters=max_snap_meters,
    )
