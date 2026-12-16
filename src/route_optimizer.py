from __future__ import annotations

from collections import Counter
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from math import ceil, isfinite

from src.duration_policy import (
    PICKUP_SERVICE_MINUTES,
    UNLOAD_SERVICE_MINUTES,
    PICKUP_SERVICE_SECONDS,
    UNLOAD_SERVICE_SECONDS,
    minutes_to_seconds_ceil,
    shift_limit_minutes_to_seconds,
    seconds_to_minutes,
)
from src.planning_types import CandidateRoute, OptimizationResult
from src.dawr_domain import max_reloads_validation_error
from src.planning_input import (
    PlanningInput,
    build_planning_input,
    screen_capacity,
)

from src.travel_matrix import (
    NodeCoordinate,
    TravelMatrixLike,
    required_node_ids,
    load_node_coordinates,
)

from src.routing_provider import build_routing_matrix
from src.road_matrix import RoadRoutingError


SOLVER_RUNTIME_SECONDS = 2.0
SOLVER_SEED = 42
LOAD_SCALE = 1000


def scale_demand(liters: Decimal) -> int:

    return int(
        (liters * LOAD_SCALE).to_integral_value(
            rounding=ROUND_CEILING
        )
    )


def scale_capacity(liters: float) -> int:

    return int(
        (
            Decimal(str(liters)) * LOAD_SCALE
        ).to_integral_value(
            rounding=ROUND_FLOOR
        )
    )


def optimize_routes(
    planning: PlanningInput,
    matrix: TravelMatrixLike,
    coordinates: tuple[NodeCoordinate, ...],
    *,
    runtime_seconds: float = SOLVER_RUNTIME_SECONDS,
) -> OptimizationResult:

    for vehicle in planning.vehicles:
        reload_error = max_reloads_validation_error(
            vehicle.spec.max_reloads
        )
        if reload_error is not None:
            raise ValueError(
                f"Vehicle {vehicle.code!r}: {reload_error}"
            )

    screen = screen_capacity(
        planning.jobs,
        planning.vehicles,
    )

    if not screen.ready:

        return OptimizationResult(
            status=screen.status,
            routes=(),
            matrix_source=matrix.source,
            message=", ".join(screen.blockers),
        )

    if not isfinite(runtime_seconds) or runtime_seconds <= 0:
        raise ValueError("Invalid solver runtime")

    jobs = planning.jobs
    vehicles = planning.vehicles

    jobs_by_node = {
        job.node_id: job
        for job in jobs
    }

    if len(jobs_by_node) != len(jobs):
        raise ValueError("Duplicate collection nodes")

    if len({job.container_id for job in jobs}) != len(jobs):
        raise ValueError("Duplicate collection jobs")

    if len({v.spec.vehicle_id for v in vehicles}) != len(vehicles):
        raise ValueError("Duplicate vehicle IDs")

    depot_ids = sorted({
        depot_id
        for vehicle in vehicles
        for depot_id in (
            vehicle.spec.start_depot_id,
            vehicle.spec.reload_depot_id,
            vehicle.spec.end_depot_id,
        )
    })

    if set(depot_ids) & set(jobs_by_node):
        raise ValueError("Depot and collection nodes overlap")

    expected_nodes = set(
        required_node_ids(planning)
    )

    if set(matrix.node_ids) != expected_nodes:
        raise ValueError("Travel matrix node mismatch")

    coordinate_map = {
        node.node_id: node
        for node in coordinates
    }

    if (
        len(coordinate_map) != len(coordinates)
        or set(coordinate_map) != expected_nodes
    ):
        raise ValueError("Routing coordinate mismatch")

    # Load the heuristic solver only after deterministic input validation.
    # Exact-reference planning and blocked plans do not need this dependency.
    import pyvrp
    from pyvrp.stop import MaxRuntime

    model = pyvrp.Model()

    locations = {}

    for node_id in sorted(expected_nodes):

        coordinate = coordinate_map[node_id]

        locations[node_id] = model.add_location(
            x=coordinate.longitude,
            y=coordinate.latitude,
            name=node_id,
        )

    depots = {}

    for depot_id in depot_ids:

        depots[depot_id] = model.add_depot(
            location=locations[depot_id],
            service_duration=0,
            name=depot_id,
        )

    for job in jobs:

        model.add_client(
            location=locations[job.node_id],
            pickup=scale_demand(job.pickup_liters),
            service_duration=PICKUP_SERVICE_SECONDS,
            required=True,
            name=job.code,
        )

    for vehicle in vehicles:

        spec = vehicle.spec

        model.add_vehicle_type(
            num_available=1,
            capacity=scale_capacity(spec.capacity_liters),
            start_depot=depots[spec.start_depot_id],
            end_depot=depots[spec.end_depot_id],
            reload_depots=(
                [depots[spec.reload_depot_id]]
                if spec.max_reloads > 0
                else []
            ),
            max_reloads=spec.max_reloads,
            shift_duration=shift_limit_minutes_to_seconds(
                spec.shift_limit_minutes
            ),
            max_overtime=0,
            # Travel duration is the optimization objective.
            # Distance remains a separately reported KPI.
            unit_distance_cost=0,
            unit_duration_cost=1,
            name=vehicle.code,
        )

    for origin_id, origin in locations.items():

        for destination_id, destination in locations.items():

            cost = matrix.get_cost(
                origin_id,
                destination_id,
            )

            if (
                not isfinite(cost.distance_km)
                or not isfinite(cost.duration_minutes)
                or cost.distance_km < 0
                or cost.duration_minutes < 0
            ):
                raise ValueError("Invalid travel cost")

            distance_meters = ceil(
                cost.distance_km * 1000
            )

            duration_seconds = minutes_to_seconds_ceil(
                cost.duration_minutes,
                field=f"travel duration {origin_id!r}->{destination_id!r}",
            )

            # Account for unloading when a loaded
            # vehicle arrives at a depot.
            if (
                origin_id in jobs_by_node
                and destination_id in depots
            ):

                duration_seconds += UNLOAD_SERVICE_SECONDS

            model.add_edge(
                origin,
                destination,
                distance=distance_meters,
                duration=duration_seconds,
            )

    result = model.solve(
        stop=MaxRuntime(runtime_seconds),
        seed=SOLVER_SEED,
        display=False,
    )

    if not result.is_feasible():

        return OptimizationResult(
            status="no_feasible_solution_found",
            routes=(),
            matrix_source=matrix.source,
            message=(
                "No feasible solution was found "
                "within the configured search budget."
            ),
        )

    candidates = []

    for route in result.best.routes():

        vehicle = vehicles[route.vehicle_type()]
        spec = vehicle.spec

        sequence = []

        for activity in route:

            if activity.is_depot():

                sequence.append(
                    depot_ids[activity.idx]
                )

            elif activity.is_client():

                sequence.append(
                    jobs[activity.idx].node_id
                )

            else:

                raise RuntimeError(
                    "Unsupported solver activity"
                )

        if len(sequence) < 3:
            raise RuntimeError("Empty candidate route")

        if sequence[0] != spec.start_depot_id:
            raise RuntimeError("Invalid route start")

        if sequence[-1] != spec.end_depot_id:
            raise RuntimeError("Invalid route end")

        trip_loads = []
        served = []
        current_load = Decimal("0")

        route_duration_seconds = 0
        distance = 0.0

        for origin, destination in zip(
            sequence,
            sequence[1:],
        ):

            cost = matrix.get_cost(
                origin,
                destination,
            )

            distance += cost.distance_km
            route_duration_seconds += minutes_to_seconds_ceil(
                cost.duration_minutes,
                field=f"travel duration {origin!r}->{destination!r}",
            )

            if destination in jobs_by_node:

                job = jobs_by_node[destination]

                current_load += job.pickup_liters

                served.append(job.container_id)

                route_duration_seconds += PICKUP_SERVICE_SECONDS

                if current_load > Decimal(
                    str(spec.capacity_liters)
                ):
                    raise RuntimeError(
                        "Candidate capacity exceeded"
                    )

            elif destination in depots:

                if current_load <= 0:
                    raise RuntimeError("Empty candidate trip")

                trip_loads.append(current_load)

                current_load = Decimal("0")

                route_duration_seconds += UNLOAD_SERVICE_SECONDS

            else:

                raise RuntimeError("Unknown route node")

        intermediate_depots = [
            node_id
            for node_id in sequence[1:-1]
            if node_id in depots
        ]

        if any(
            node_id != spec.reload_depot_id
            for node_id in intermediate_depots
        ):
            raise RuntimeError("Unexpected reload depot")

        if len(intermediate_depots) > spec.max_reloads:
            raise RuntimeError("Reload limit exceeded")

        shift_limit_seconds = shift_limit_minutes_to_seconds(
            spec.shift_limit_minutes
        )
        if route_duration_seconds > shift_limit_seconds:
            raise RuntimeError("Shift duration exceeded")

        candidates.append(
            CandidateRoute(
                vehicle_id=spec.vehicle_id,
                vehicle_code=vehicle.code,
                node_sequence=tuple(sequence),
                trip_loads_liters=tuple(trip_loads),
                served_container_ids=tuple(served),
                distance_km=distance,
                duration_minutes=seconds_to_minutes(route_duration_seconds),
            )
        )

    expected_coverage = Counter(
        job.container_id
        for job in jobs
    )

    actual_coverage = Counter(
        container_id
        for route in candidates
        for container_id in route.served_container_ids
    )

    if actual_coverage != expected_coverage:

        raise RuntimeError(
            "Candidate collection coverage mismatch"
        )

    if len({
        route.vehicle_id
        for route in candidates
    }) != len(candidates):

        raise RuntimeError("Vehicle assigned more than once")

    return OptimizationResult(
        status="candidate_found",
        routes=tuple(candidates),
        matrix_source=matrix.source,
    )


def main() -> None:

    planning = build_planning_input()

    screen = screen_capacity(
        planning.jobs,
        planning.vehicles,
    )

    if not screen.ready:

        print(f"Planning status: {screen.status}")
        print(f"Blockers: {screen.blockers}")

        return

    coordinates = load_node_coordinates(
        required_node_ids(planning)
    )

    try:
        matrix = build_routing_matrix(coordinates)
    except RoadRoutingError as exc:
        raise SystemExit(
            f"Routing failed: {exc}. No offline fallback was attempted."
        ) from exc

    result = optimize_routes(
        planning,
        matrix,
        coordinates,
    )

    print("\n=== DAWR ROUTE OPTIMIZATION ===")
    print("Solver: PyVRP")
    print(f"Matrix source: {result.matrix_source}")
    print("Automatic fallback: DISABLED")
    print(f"Status: {result.status}")

    if result.status != "candidate_found":

        print(result.message)
        return

    total_trips = 0
    total_served = 0

    for route in result.routes:

        trips = len(route.trip_loads_liters)

        total_trips += trips
        total_served += len(route.served_container_ids)

        print(f"\nVehicle: {route.vehicle_code}")

        print(
            "Route: "
            + " -> ".join(route.node_sequence)
        )

        print(f"Trips: {trips}")
        print(f"Intermediate reloads: {trips - 1}")

        for number, load in enumerate(
            route.trip_loads_liters,
            start=1,
        ):

            print(f"Trip {number} load: {load:.2f} L")

        print(f"Distance: {route.distance_km:.3f} km")

        print(
            f"Duration: "
            f"{route.duration_minutes:.2f} min"
        )

    print("\n=== OPTIMIZATION SUMMARY ===")

    print(f"Used vehicles: {len(result.routes)}")
    print(f"Total trips: {total_trips}")
    print(f"Served containers: {total_served}")

    print(
        f"Total distance: "
        f"{result.total_distance_km:.3f} km"
    )

    print(
        f"Total duration: "
        f"{result.total_duration_minutes:.2f} min"
    )

    print("Coverage check: PASS")
    print("Capacity check: PASS")
    print("Reload limit check: PASS")
    print("Shift duration check: PASS")
    print("Independent domain validation: PENDING")
    print("Global optimality proven: NO")
    print(
        "Routing data: "
        + (
            "OSRM driving road-network matrix"
            if matrix.source == "osrm_driving"
            else "offline estimate (not road-network verified)"
        )
    )

    print("\nROUTE CANDIDATE: READY")


if __name__ == "__main__":
    main()
