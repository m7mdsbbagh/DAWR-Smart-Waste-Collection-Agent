from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from math import asin, cos, isfinite, radians, sin, sqrt
from typing import Mapping, Protocol

from sqlalchemy import func, select
from sqlalchemy.engine import Connection

from src.dawr_domain import NodeCoordinate, TravelCost
from src.planning_input import (
    PlanningInput,
    build_planning_input,
    screen_capacity,
)


EARTH_RADIUS_KM = 6371.0088
DEFAULT_DETOUR_FACTOR = 1.30
DEFAULT_SPEED_KMH = 25.0


@dataclass(frozen=True, slots=True)
class TravelMatrix:
    node_ids: tuple[str, ...]
    costs: dict[tuple[str, str], TravelCost]
    source: str
    detour_factor: float
    average_speed_kmh: float

    def get_cost(
        self,
        origin: str,
        destination: str,
    ) -> TravelCost:

        return self.costs[(origin, destination)]


class TravelMatrixLike(Protocol):
    """Common read-only contract for estimated and road-network matrices."""

    @property
    def node_ids(self) -> tuple[str, ...]:
        ...

    @property
    def costs(self) -> Mapping[tuple[str, str], TravelCost]:
        ...

    @property
    def source(self) -> str:
        ...

    def get_cost(
        self,
        origin: str,
        destination: str,
    ) -> TravelCost:
        ...


def haversine_km(
    origin: NodeCoordinate,
    destination: NodeCoordinate,
) -> float:

    lat1 = radians(origin.latitude)
    lat2 = radians(destination.latitude)

    delta_lat = lat2 - lat1
    delta_lon = radians(
        destination.longitude - origin.longitude
    )

    a = (
        sin(delta_lat / 2) ** 2
        + cos(lat1)
        * cos(lat2)
        * sin(delta_lon / 2) ** 2
    )

    a = max(0.0, min(1.0, a))

    return 2 * EARTH_RADIUS_KM * asin(sqrt(a))


def required_node_ids(
    planning: PlanningInput,
) -> tuple[str, ...]:

    ids = {job.node_id for job in planning.jobs}

    for vehicle in planning.vehicles:

        spec = vehicle.spec

        ids.update((
            spec.start_depot_id,
            spec.reload_depot_id,
            spec.end_depot_id,
        ))

    return tuple(sorted(ids))


def load_node_coordinates(
    node_ids: tuple[str, ...],
    *,
    connection: Connection | None = None,
) -> tuple[NodeCoordinate, ...]:

    if not node_ids:
        return ()

    from src.database import engine, DB_SCHEMA
    from src.models import Base

    nodes = Base.metadata.tables[f"{DB_SCHEMA}.routing_nodes"]

    statement = (
        select(
            nodes.c.node_id,
            func.ST_X(nodes.c.location).label("longitude"),
            func.ST_Y(nodes.c.location).label("latitude"),
        )
        .where(
            nodes.c.node_id.in_(node_ids),
            nodes.c.is_active.is_(True),
        )
        .order_by(nodes.c.node_id)
    )

    manager = (
        nullcontext(connection)
        if connection is not None
        else engine.connect()
    )

    with manager as db:
        rows = db.execute(statement).mappings().all()

    coordinates = tuple(
        NodeCoordinate(
            node_id=row["node_id"],
            longitude=float(row["longitude"]),
            latitude=float(row["latitude"]),
        )
        for row in rows
    )

    found = {node.node_id for node in coordinates}
    missing = set(node_ids) - found

    if missing:
        raise RuntimeError(
            f"Missing or inactive routing nodes: {sorted(missing)}"
        )

    return coordinates


def build_estimated_matrix(
    coordinates: tuple[NodeCoordinate, ...],
    *,
    detour_factor: float = DEFAULT_DETOUR_FACTOR,
    average_speed_kmh: float = DEFAULT_SPEED_KMH,
) -> TravelMatrix:

    if not isfinite(detour_factor) or detour_factor < 1:
        raise ValueError("Detour factor must be finite and >= 1")

    if (
        not isfinite(average_speed_kmh)
        or average_speed_kmh <= 0
    ):
        raise ValueError("Average speed must be finite and positive")

    if not coordinates:
        raise ValueError("No routing coordinates provided")

    node_ids = tuple(node.node_id for node in coordinates)

    if len(set(node_ids)) != len(node_ids):
        raise ValueError("Duplicate routing node IDs")

    costs = {}

    for origin in coordinates:

        for destination in coordinates:

            distance_km = (
                haversine_km(origin, destination)
                * detour_factor
            )

            duration_minutes = (
                distance_km / average_speed_kmh * 60
            )

            costs[(origin.node_id, destination.node_id)] = TravelCost(
                distance_km=distance_km,
                duration_minutes=duration_minutes,
            )

    return TravelMatrix(
        node_ids=node_ids,
        costs=costs,
        source="offline_estimated",
        detour_factor=detour_factor,
        average_speed_kmh=average_speed_kmh,
    )


def build_travel_matrix(
    planning: PlanningInput,
    *,
    connection: Connection | None = None,
) -> TravelMatrix:

    coordinates = load_node_coordinates(
        required_node_ids(planning),
        connection=connection,
    )

    return build_estimated_matrix(coordinates)


def print_distance_matrix(matrix: TravelMatrix) -> None:

    width = max(
        12,
        max(map(len, matrix.node_ids)) + 2,
    )

    print("\n=== DISTANCE MATRIX (ESTIMATED KM) ===")

    print(
        "FROM / TO".ljust(width)
        + "".join(
            node_id.rjust(width)
            for node_id in matrix.node_ids
        )
    )

    for origin in matrix.node_ids:

        values = [
            f"{matrix.get_cost(origin, destination).distance_km:.3f}"
            for destination in matrix.node_ids
        ]

        print(
            origin.ljust(width)
            + "".join(value.rjust(width) for value in values)
        )


def main() -> None:

    planning = build_planning_input()

    screen = screen_capacity(
        planning.jobs,
        planning.vehicles,
    )

    if not screen.ready:

        print(f"Planning status: {screen.status}")

        for blocker in screen.blockers:
            print(f"Blocker: {blocker}")

        raise SystemExit("Travel matrix not generated.")

    matrix = build_travel_matrix(planning)
    node_count = len(matrix.node_ids)

    print("\n=== DAWR TRAVEL COST MATRIX ===")
    print(f"Source: {matrix.source}")
    print(f"Routing nodes: {node_count}")
    print(f"Matrix entries: {len(matrix.costs)}")
    print(f"Directed travel legs: {node_count * (node_count - 1)}")
    print(f"Detour factor: {matrix.detour_factor}")
    print(f"Average speed: {matrix.average_speed_kmh} km/h")
    print("Road network verified: NO")

    print_distance_matrix(matrix)

    print("\nTRAVEL MATRIX: READY")
    print("Estimated costs only. Not actual road distances.")


if __name__ == "__main__":
    main()
