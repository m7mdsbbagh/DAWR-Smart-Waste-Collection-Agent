from __future__ import annotations

import json

from dataclasses import dataclass
from math import isfinite
from urllib.error import URLError
from urllib.request import Request, urlopen

from src.dawr_domain import NodeCoordinate, TravelCost


DEFAULT_OSRM_URL = "https://router.project-osrm.org"
DEFAULT_TIMEOUT_SECONDS = 15
DEFAULT_MAX_SNAP_METERS = 100
MAX_ROUTING_NODES = 50
MAX_RESPONSE_BYTES = 2_000_000


class RoadRoutingError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class RoadMatrix:
    node_ids: tuple[str, ...]
    costs: dict[tuple[str, str], TravelCost]
    snap_distances_meters: dict[str, float]
    source: str = "osrm_driving"

    def get_cost(
        self,
        origin: str,
        destination: str,
    ) -> TravelCost:

        return self.costs[(origin, destination)]


def validate_coordinates(
    coordinates: tuple[NodeCoordinate, ...],
) -> None:

    if not 2 <= len(coordinates) <= MAX_ROUTING_NODES:
        raise ValueError(
            f"Expected 2 to {MAX_ROUTING_NODES} routing nodes"
        )

    if len({
        node.node_id for node in coordinates
    }) != len(coordinates):
        raise ValueError("Duplicate routing node IDs")


def build_osrm_url(
    coordinates: tuple[NodeCoordinate, ...],
    *,
    base_url: str = DEFAULT_OSRM_URL,
) -> str:

    validate_coordinates(coordinates)

    coordinate_string = ";".join(
        f"{node.longitude:.8f},{node.latitude:.8f}"
        for node in coordinates
    )

    return (
        f"{base_url.rstrip('/')}"
        f"/table/v1/driving/{coordinate_string}"
        "?annotations=duration,distance"
    )


def request_json(
    url: str,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict:

    request = Request(
        url,
        headers={
            "User-Agent": "DAWR-Research-Prototype/0.1",
            "Accept": "application/json",
        },
    )

    try:

        with urlopen(
            request,
            timeout=timeout_seconds,
        ) as response:

            body = response.read(
                MAX_RESPONSE_BYTES + 1
            )

        if len(body) > MAX_RESPONSE_BYTES:
            raise RoadRoutingError(
                "OSRM response exceeded size limit"
            )

        payload = json.loads(body)

    except (
        URLError,
        TimeoutError,
        OSError,
        ValueError,
    ) as exc:

        raise RoadRoutingError(
            f"OSRM request failed: {exc}"
        ) from exc

    if not isinstance(payload, dict):
        raise RoadRoutingError(
            "Invalid OSRM response"
        )

    return payload


def valid_number(value) -> bool:

    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
        and value >= 0
    )


def validate_grid(
    grid,
    size: int,
    name: str,
) -> None:

    if not isinstance(grid, list) or len(grid) != size:

        raise RoadRoutingError(
            f"Invalid {name} matrix size"
        )

    for row in grid:

        if not isinstance(row, list) or len(row) != size:

            raise RoadRoutingError(
                f"Invalid {name} matrix row"
            )


def parse_osrm_response(
    payload: dict,
    coordinates: tuple[NodeCoordinate, ...],
    *,
    max_snap_meters: float = DEFAULT_MAX_SNAP_METERS,
) -> RoadMatrix:

    validate_coordinates(coordinates)

    if not isfinite(max_snap_meters) or max_snap_meters <= 0:
        raise ValueError("Invalid snapping distance limit")

    if payload.get("code") != "Ok":

        raise RoadRoutingError(
            f"OSRM returned: "
            f"{payload.get('code', 'Unknown')} - "
            f"{payload.get('message', '')}"
        )

    if payload.get("fallback_speed_cells"):

        raise RoadRoutingError(
            "Estimated fallback cells are not permitted"
        )

    size = len(coordinates)

    distances = payload.get("distances")
    durations = payload.get("durations")

    validate_grid(distances, size, "distance")
    validate_grid(durations, size, "duration")

    sources = payload.get("sources")
    destinations = payload.get("destinations")

    for waypoints in (sources, destinations):

        if (
            not isinstance(waypoints, list)
            or len(waypoints) != size
        ):
            raise RoadRoutingError(
                "Invalid OSRM waypoint count"
            )

    node_ids = tuple(
        node.node_id
        for node in coordinates
    )

    snap_distances = {}

    for index, node_id in enumerate(node_ids):

        source = sources[index]
        destination = destinations[index]

        if not isinstance(source, dict):
            raise RoadRoutingError("Invalid source waypoint")

        if not isinstance(destination, dict):
            raise RoadRoutingError("Invalid destination waypoint")

        source_snap = source.get("distance")
        destination_snap = destination.get("distance")

        if (
            not valid_number(source_snap)
            or not valid_number(destination_snap)
        ):
            raise RoadRoutingError(
                f"Invalid snapping distance: {node_id}"
            )

        snap_distance = max(
            source_snap,
            destination_snap,
        )

        if snap_distance > max_snap_meters:

            raise RoadRoutingError(
                f"Node too far from road: {node_id} "
                f"({snap_distance:.2f} m)"
            )

        snap_distances[node_id] = float(snap_distance)

    costs = {}

    for i, origin in enumerate(node_ids):

        for j, destination in enumerate(node_ids):

            distance = distances[i][j]
            duration = durations[i][j]

            if (
                not valid_number(distance)
                or not valid_number(duration)
            ):

                raise RoadRoutingError(
                    f"Missing or invalid road connection: "
                    f"{origin} -> {destination}"
                )

            if i == j and (distance != 0 or duration != 0):

                raise RoadRoutingError(
                    "Non-zero matrix diagonal"
                )

            costs[(origin, destination)] = TravelCost(
                distance_km=distance / 1000,
                duration_minutes=duration / 60,
            )

    return RoadMatrix(
        node_ids=node_ids,
        costs=costs,
        snap_distances_meters=snap_distances,
    )


def build_road_matrix(
    coordinates: tuple[NodeCoordinate, ...],
    *,
    base_url: str = DEFAULT_OSRM_URL,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_snap_meters: float = DEFAULT_MAX_SNAP_METERS,
) -> RoadMatrix:

    if not isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("Invalid HTTP timeout")

    url = build_osrm_url(
        coordinates,
        base_url=base_url,
    )

    payload = request_json(
        url,
        timeout_seconds=timeout_seconds,
    )

    return parse_osrm_response(
        payload,
        coordinates,
        max_snap_meters=max_snap_meters,
    )


def main() -> None:

    # Public coordinates from the OSRM documentation.
    # No DAWR database coordinates are transmitted.

    coordinates = (
        NodeCoordinate("A", 13.388860, 52.517037),
        NodeCoordinate("B", 13.397634, 52.529407),
        NodeCoordinate("C", 13.428555, 52.523219),
    )

    print("\n=== DAWR OSRM CONNECTIVITY TEST ===")
    print("Dataset: OSRM documentation example")

    try:

        matrix = build_road_matrix(coordinates)

    except RoadRoutingError as exc:

        print(f"OSRM error: {exc}")
        print("ROAD MATRIX: FAIL")
        raise SystemExit(1)

    print(f"Source: {matrix.source}")
    print(f"Routing nodes: {len(matrix.node_ids)}")
    print(f"Matrix entries: {len(matrix.costs)}")

    print("\n=== ROAD SNAPPING ===")

    for node_id, distance in (
        matrix.snap_distances_meters.items()
    ):

        print(f"{node_id}: {distance:.2f} m")

    print("\n=== DIRECTED ROAD COSTS ===")

    for origin in matrix.node_ids:

        for destination in matrix.node_ids:

            if origin == destination:
                continue

            cost = matrix.get_cost(
                origin,
                destination,
            )

            print(
                f"{origin} -> {destination}: "
                f"{cost.distance_km:.3f} km | "
                f"{cost.duration_minutes:.2f} min"
            )

    print("\nEstimated fallback used: NO")
    print("Database modified: NO")
    print("ROAD MATRIX: PASS")


if __name__ == "__main__":
    main()
