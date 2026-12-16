"""Road-network geometry for the synthetic Phase 2 planning visualization.

The OSRM Table matrix remains the routing-cost source used by the solver.
This module calls the OSRM Route service only after a plan has been computed
and independently validated. It renders the solver's ordered node sequence;
it never changes, reorders, or re-optimizes that sequence.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from math import asin, cos, isfinite, radians, sin, sqrt
from time import perf_counter_ns
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode

from src.dawr_domain import NodeCoordinate
from src.road_matrix import (
    DEFAULT_MAX_SNAP_METERS,
    DEFAULT_OSRM_URL,
    MAX_ROUTING_NODES,
    RoadRoutingError,
    request_json,
    valid_number,
)


ROUTE_GEOMETRY_TIMEOUT_SECONDS = 12.0
MAX_ROUTE_GEOMETRY_POINTS = 20_000
MAX_ROUTE_MAP_RESPONSE_BYTES = 1_000_000
MAX_ROUTE_MAP_WORKERS = 2
DISTANCE_ABSOLUTE_TOLERANCE_METERS = 30.0
DISTANCE_RELATIVE_TOLERANCE = 0.02
DURATION_ABSOLUTE_TOLERANCE_SECONDS = 5.0
DURATION_RELATIVE_TOLERANCE = 0.02
GEOMETRY_ENDPOINT_TOLERANCE_METERS = 50.0
OSRM_ROUTE_PROVIDER = "OSRM Route API"
OSRM_COORDINATE_PROVENANCE = (
    "published_intersection_references_used_as_synthetic_access_anchors"
)


class RouteGeometryError(RoadRoutingError):
    """A route geometry response cannot safely represent a planned route."""

    def __init__(self, message: str, *, code: str = "route_geometry_invalid") -> None:
        super().__init__(message)
        self.code = code


def _haversine_meters(
    first: Sequence[float],
    second: Sequence[float],
) -> float:
    lon1, lat1 = first
    lon2, lat2 = second
    lat1_radians = radians(lat1)
    lat2_radians = radians(lat2)
    delta_lat = radians(lat2 - lat1)
    delta_lon = radians(lon2 - lon1)
    value = (
        sin(delta_lat / 2) ** 2
        + cos(lat1_radians) * cos(lat2_radians) * sin(delta_lon / 2) ** 2
    )
    value = max(0.0, min(1.0, value))
    return 2 * 6_371_008.8 * asin(sqrt(value))


def _valid_coordinate_pair(value: Any) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) >= 2
        and valid_number(value[0])
        and valid_number(value[1])
        and -180 <= value[0] <= 180
        and -90 <= value[1] <= 90
    )


def build_osrm_route_url(
    coordinates: Sequence[NodeCoordinate],
    *,
    base_url: str = DEFAULT_OSRM_URL,
) -> str:
    """Build a Route API URL while preserving repeated reload-depot waypoints."""
    if not isinstance(coordinates, (list, tuple)):
        raise ValueError("Route coordinates must be a sequence")
    if not 2 <= len(coordinates) <= MAX_ROUTING_NODES:
        raise ValueError(
            f"Expected 2 to {MAX_ROUTING_NODES} route coordinates"
        )
    if any(not isinstance(item, NodeCoordinate) for item in coordinates):
        raise ValueError("Every route coordinate must be a NodeCoordinate")

    coordinate_string = ";".join(
        f"{item.longitude:.8f},{item.latitude:.8f}"
        for item in coordinates
    )
    query = urlencode({
        "alternatives": "false",
        "steps": "false",
        "geometries": "geojson",
        "overview": "full",
    })
    return (
        f"{base_url.rstrip('/')}/route/v1/driving/"
        f"{coordinate_string}?{query}"
    )


def _distance_tolerance(expected_meters: float) -> float:
    return max(
        DISTANCE_ABSOLUTE_TOLERANCE_METERS,
        abs(expected_meters) * DISTANCE_RELATIVE_TOLERANCE,
    )


def _duration_tolerance(expected_seconds: float) -> float:
    return max(
        DURATION_ABSOLUTE_TOLERANCE_SECONDS,
        abs(expected_seconds) * DURATION_RELATIVE_TOLERANCE,
    )


def parse_osrm_route_response(
    payload: dict[str, Any],
    *,
    node_sequence: Sequence[str],
    coordinates: Sequence[NodeCoordinate],
    matrix: Any,
    max_snap_meters: float = DEFAULT_MAX_SNAP_METERS,
) -> dict[str, Any]:
    """Validate geometry, waypoint order, snapping and Table-matrix leg costs."""
    if len(node_sequence) != len(coordinates) or len(node_sequence) < 2:
        raise ValueError("Route node sequence and coordinate count must match")
    if not isfinite(max_snap_meters) or max_snap_meters <= 0:
        raise ValueError("Invalid route snapping limit")
    if not isinstance(payload, dict) or payload.get("code") != "Ok":
        code = payload.get("code") if isinstance(payload, dict) else None
        raise RouteGeometryError(
            f"OSRM Route API returned {code or 'an invalid response'}",
            code=str(code or "route_geometry_invalid").lower(),
        )

    routes = payload.get("routes")
    waypoints = payload.get("waypoints")
    if not isinstance(routes, list) or len(routes) != 1:
        raise RouteGeometryError("OSRM did not return exactly one route")
    if not isinstance(waypoints, list) or len(waypoints) != len(node_sequence):
        raise RouteGeometryError("OSRM waypoint count does not match solver sequence")

    route = routes[0]
    if not isinstance(route, dict):
        raise RouteGeometryError("OSRM route payload is invalid")

    geometry = route.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise RouteGeometryError("OSRM did not return a GeoJSON LineString")
    geometry_coordinates = geometry.get("coordinates")
    if (
        not isinstance(geometry_coordinates, list)
        or not 2 <= len(geometry_coordinates) <= MAX_ROUTE_GEOMETRY_POINTS
        or any(not _valid_coordinate_pair(item) for item in geometry_coordinates)
    ):
        raise RouteGeometryError("OSRM route geometry coordinates are invalid")

    route_distance = route.get("distance")
    route_duration = route.get("duration")
    if not valid_number(route_distance) or not valid_number(route_duration):
        raise RouteGeometryError("OSRM route totals are invalid")

    legs = route.get("legs")
    if not isinstance(legs, list) or len(legs) != len(node_sequence) - 1:
        raise RouteGeometryError("OSRM route-leg count does not match solver sequence")

    serialized_waypoints: list[dict[str, Any]] = []
    for index, (node_id, input_coordinate, waypoint) in enumerate(
        zip(node_sequence, coordinates, waypoints)
    ):
        if not isinstance(waypoint, dict):
            raise RouteGeometryError("OSRM returned an invalid waypoint")
        location = waypoint.get("location")
        snap_distance = waypoint.get("distance")
        if not _valid_coordinate_pair(location) or not valid_number(snap_distance):
            raise RouteGeometryError(f"OSRM waypoint is invalid: {node_id}")
        if snap_distance > max_snap_meters:
            raise RouteGeometryError(
                f"Route waypoint exceeds the {max_snap_meters:.0f} m snap limit: {node_id}",
                code="route_waypoint_snap_exceeded",
            )
        serialized_waypoints.append({
            "node_id": node_id,
            "input_coordinates": [input_coordinate.longitude, input_coordinate.latitude],
            "coordinates": [float(location[0]), float(location[1])],
            "snap_distance_meters": round(float(snap_distance), 3),
            "sequence_index": index,
        })

    if (
        _haversine_meters(geometry_coordinates[0], serialized_waypoints[0]["coordinates"])
        > GEOMETRY_ENDPOINT_TOLERANCE_METERS
        or _haversine_meters(geometry_coordinates[-1], serialized_waypoints[-1]["coordinates"])
        > GEOMETRY_ENDPOINT_TOLERANCE_METERS
    ):
        raise RouteGeometryError("Route geometry endpoints do not match snapped waypoints")

    reconciled_legs: list[dict[str, Any]] = []
    max_distance_delta = 0.0
    max_duration_delta = 0.0
    for index, leg in enumerate(legs):
        if not isinstance(leg, dict):
            raise RouteGeometryError("OSRM returned an invalid route leg")
        route_leg_distance = leg.get("distance")
        route_leg_duration = leg.get("duration")
        if not valid_number(route_leg_distance) or not valid_number(route_leg_duration):
            raise RouteGeometryError("OSRM route leg has invalid costs")

        origin_id = node_sequence[index]
        destination_id = node_sequence[index + 1]
        try:
            table_cost = matrix.get_cost(origin_id, destination_id)
        except (AttributeError, KeyError, TypeError) as exc:
            raise RouteGeometryError(
                "Solver route leg is missing from the original OSRM Table matrix"
            ) from exc

        table_distance_m = float(table_cost.distance_km) * 1000.0
        table_duration_s = float(table_cost.duration_minutes) * 60.0
        distance_delta = abs(float(route_leg_distance) - table_distance_m)
        duration_delta = abs(float(route_leg_duration) - table_duration_s)
        distance_tolerance = _distance_tolerance(table_distance_m)
        duration_tolerance = _duration_tolerance(table_duration_s)
        matched = (
            distance_delta <= distance_tolerance
            and duration_delta <= duration_tolerance
        )
        max_distance_delta = max(max_distance_delta, distance_delta)
        max_duration_delta = max(max_duration_delta, duration_delta)
        reconciled_legs.append({
            "from_node_id": origin_id,
            "to_node_id": destination_id,
            "table_distance_meters": round(table_distance_m, 3),
            "route_distance_meters": round(float(route_leg_distance), 3),
            "distance_delta_meters": round(distance_delta, 3),
            "distance_tolerance_meters": round(distance_tolerance, 3),
            "table_duration_seconds": round(table_duration_s, 3),
            "route_duration_seconds": round(float(route_leg_duration), 3),
            "duration_delta_seconds": round(duration_delta, 3),
            "duration_tolerance_seconds": round(duration_tolerance, 3),
            "matched": matched,
        })
        if not matched:
            raise RouteGeometryError(
                f"OSRM Route leg does not reconcile with the planning matrix: "
                f"{origin_id} -> {destination_id}",
                code="route_matrix_reconciliation_failed",
            )

    legs_distance_total = sum(item["route_distance_meters"] for item in reconciled_legs)
    legs_duration_total = sum(item["route_duration_seconds"] for item in reconciled_legs)
    if (
        abs(legs_distance_total - float(route_distance)) > max(1.0, float(route_distance) * 0.001)
        or abs(legs_duration_total - float(route_duration)) > max(1.0, float(route_duration) * 0.001)
    ):
        raise RouteGeometryError("OSRM route totals do not match the sum of its legs")

    return {
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [float(item[0]), float(item[1])]
                for item in geometry_coordinates
            ],
        },
        "waypoints": serialized_waypoints,
        "legs": reconciled_legs,
        "route_api_distance_meters": round(float(route_distance), 3),
        "route_api_duration_seconds": round(float(route_duration), 3),
        "matrix_reconciliation": {
            "passed": True,
            "leg_count": len(reconciled_legs),
            "max_distance_delta_meters": round(max_distance_delta, 3),
            "max_duration_delta_seconds": round(max_duration_delta, 3),
        },
    }


def build_osrm_route_geometry(
    node_sequence: Sequence[str],
    coordinates_by_id: Mapping[str, NodeCoordinate],
    matrix: Any,
    *,
    base_url: str = DEFAULT_OSRM_URL,
    timeout_seconds: float = ROUTE_GEOMETRY_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Request and validate one vehicle's route geometry in solver stop order."""
    if not isinstance(node_sequence, (list, tuple)):
        raise ValueError("Solver node sequence must be a list or tuple")
    if not 2 <= len(node_sequence) <= MAX_ROUTING_NODES:
        raise ValueError("Solver route sequence is outside the supported size")
    try:
        coordinates = tuple(coordinates_by_id[node_id] for node_id in node_sequence)
    except KeyError as exc:
        raise RouteGeometryError(
            f"Solver route references a node without coordinates: {exc.args[0]}"
        ) from exc

    url = build_osrm_route_url(coordinates, base_url=base_url)
    started_ns = perf_counter_ns()
    payload = request_json(url, timeout_seconds=timeout_seconds)
    request_duration_ms = round((perf_counter_ns() - started_ns) / 1_000_000, 3)
    parsed = parse_osrm_route_response(
        payload,
        node_sequence=node_sequence,
        coordinates=coordinates,
        matrix=matrix,
    )
    parsed["request_duration_ms"] = request_duration_ms
    return parsed


def _serialize_route_for_map(
    artifact: Any,
    route: Any,
    *,
    base_url: str = DEFAULT_OSRM_URL,
    route_builder=build_osrm_route_geometry,
) -> dict[str, Any]:
    outcome = artifact.outcome
    candidate = outcome.candidate
    if (
        not outcome.valid
        or candidate is None
        or candidate.matrix_source != "osrm_driving"
        or artifact.routing_matrix is None
    ):
        raise RouteGeometryError("A validated OSRM-backed plan is required for map rendering")

    coordinates_by_id = {
        coordinate.node_id: coordinate
        for coordinate in artifact.routing_coordinates
    }
    geometry = route_builder(
        route.node_sequence,
        coordinates_by_id,
        artifact.routing_matrix,
        base_url=base_url,
    )

    jobs_by_node = {
        job.node_id: job
        for job in artifact.planning.jobs
    }
    depot_ids = {
        depot_id
        for vehicle in artifact.planning.vehicles
        for depot_id in (
            vehicle.spec.start_depot_id,
            vehicle.spec.reload_depot_id,
            vehicle.spec.end_depot_id,
        )
    }
    stop_number = 0
    waypoints: list[dict[str, Any]] = []
    for item in geometry["waypoints"]:
        node_id = item["node_id"]
        job = jobs_by_node.get(node_id)
        if job is not None:
            stop_number += 1
            waypoints.append({
                **item,
                "kind": "collection",
                "visit_number": stop_number,
                "label": job.code,
                "container_id": job.container_id,
                "pickup_liters": format(job.pickup_liters, "f"),
            })
        elif node_id in depot_ids:
            index = item["sequence_index"]
            waypoints.append({
                **item,
                "kind": "depot",
                "visit_number": None,
                "label": (
                    f"Reload depot {node_id}"
                    if 0 < index < len(route.node_sequence) - 1
                    else f"Depot {node_id}"
                ),
                "container_id": None,
                "pickup_liters": None,
            })
        else:
            raise RouteGeometryError(
                f"Solver route contains an unclassified node: {node_id}"
            )

    verified = outcome.validation.routes[route.vehicle_id]
    return {
        "vehicle_code": route.vehicle_code,
        "trip_count": verified.trip_count,
        "reload_count": verified.reload_count,
        "distance_km": round(verified.distance_km, 3),
        "duration_minutes": round(verified.duration_minutes, 3),
        "served_container_ids": list(route.served_container_ids),
        "node_sequence": list(route.node_sequence),
        "geometry": geometry["geometry"],
        "waypoints": waypoints,
        "legs": geometry["legs"],
        "route_api_distance_meters": geometry["route_api_distance_meters"],
        "route_api_duration_seconds": geometry["route_api_duration_seconds"],
        "matrix_reconciliation": geometry["matrix_reconciliation"],
        "request_duration_ms": geometry["request_duration_ms"],
    }


def build_session_route_map(session: Any) -> dict[str, Any]:
    """Build map-only geometry for the two validated plans in the OSRM fixture.

    A geometry failure is returned as a map status and never invalidates the
    already validated plans or blocks draft persistence.
    """
    if (
        getattr(session, "scenario_id", None) != "synthetic_vehicle_failure_osrm_v1"
        or getattr(session, "data_provenance", None) != "synthetic"
        or getattr(session, "collection_mode", None) != "simulation"
        or not getattr(session, "fixture_sha256", None)
    ):
        return {"status": "not_applicable", "reason_code": "non_osrm_synthetic_fixture"}

    artifacts = {
        artifact.kind: artifact
        for artifact in session.plans.values()
        if artifact.kind in {"baseline", "recovery"}
    }
    if not {"baseline", "recovery"}.issubset(artifacts):
        return {"status": "incomplete", "reason_code": "baseline_or_recovery_missing"}

    route_tasks: list[tuple[str, Any, Any]] = []
    for kind in ("baseline", "recovery"):
        artifact = artifacts[kind]
        candidate = artifact.outcome.candidate
        if (
            not artifact.outcome.valid
            or candidate is None
            or candidate.matrix_source != "osrm_driving"
            or artifact.routing_matrix is None
            or not artifact.routing_coordinates
        ):
            return {"status": "unavailable", "reason_code": "validated_osrm_plan_required"}
        for route in candidate.routes:
            route_tasks.append((kind, artifact, route))

    started_ns = perf_counter_ns()
    serialized: dict[str, list[dict[str, Any]]] = {"baseline": [], "recovery": []}
    failures: list[dict[str, str]] = []

    route_base_url = getattr(session, "routing_base_url", None) or DEFAULT_OSRM_URL

    def build_one(task: tuple[str, Any, Any]) -> tuple[str, dict[str, Any]]:
        kind, artifact, route = task
        return kind, _serialize_route_for_map(
            artifact,
            route,
            base_url=route_base_url,
        )

    with ThreadPoolExecutor(max_workers=MAX_ROUTE_MAP_WORKERS) as executor:
        futures = [executor.submit(build_one, task) for task in route_tasks]
        for task, future in zip(route_tasks, futures):
            kind, artifact, route = task
            try:
                result_kind, route_payload = future.result()
                serialized[result_kind].append(route_payload)
            except Exception as exc:
                code = getattr(exc, "code", "route_geometry_unavailable")
                failures.append({
                    "plan_kind": kind,
                    "vehicle_code": route.vehicle_code,
                    "reason_code": str(code),
                })

    duration_ms = round((perf_counter_ns() - started_ns) / 1_000_000, 3)
    if failures:
        return {
            "status": "unavailable",
            "provider": OSRM_ROUTE_PROVIDER,
            "profile": "driving",
            "reason_code": "one_or_more_routes_unavailable",
            "failed_routes": failures,
            "request_count": len(route_tasks),
            "duration_ms": duration_ms,
        }

    excluded = [
        {"vehicle_code": item.code, "reason": item.reason}
        for item in artifacts["recovery"].planning.excluded_vehicles
    ]
    result = {
        "status": "ready",
        "provider": OSRM_ROUTE_PROVIDER,
        "profile": "driving",
        "geometry_format": "geojson",
        "data_provenance": "synthetic",
        "coordinate_provenance": OSRM_COORDINATE_PROVENANCE,
        "matrix_source": "osrm_driving",
        "note": (
            "Geometry follows the stop order selected by PyVRP. OSRM Route API "
            "renders the ordered road path; it does not re-optimize stops. "
            "Plan distance and duration remain the validated Table-matrix metrics."
        ),
        "plans": {
            kind: {
                "plan_id": artifacts[kind].plan_id,
                "route_count": len(serialized[kind]),
                "routes": serialized[kind],
            }
            for kind in ("baseline", "recovery")
        },
        "excluded_vehicles": excluded,
        "request_count": len(route_tasks),
        "duration_ms": duration_ms,
        "matrix_reconciliation_passed": True,
    }
    encoded_size = len(
        json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    if encoded_size > MAX_ROUTE_MAP_RESPONSE_BYTES:
        return {
            "status": "unavailable",
            "provider": OSRM_ROUTE_PROVIDER,
            "profile": "driving",
            "reason_code": "route_map_response_too_large",
            "request_count": len(route_tasks),
            "duration_ms": duration_ms,
        }
    return result
