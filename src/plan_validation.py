from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from math import isclose, isfinite

from src.dawr_domain import (
    RoutePlan,
    RouteStop,
    ValidationResult,
    validate_collection_plan,
)

from src.planning_input import (
    PlanningInput,
    PlanningVehicle,
    build_planning_input,
    screen_capacity,
)

from src.travel_matrix import (
    TravelMatrixLike,
    required_node_ids,
    load_node_coordinates,
)

from src.duration_policy import (
    PICKUP_SERVICE_MINUTES,
    UNLOAD_SERVICE_MINUTES,
)
from src.planning_types import CandidateRoute, OptimizationResult


from src.routing_provider import build_routing_matrix
from src.road_matrix import RoadRoutingError


@dataclass(frozen=True, slots=True)
class PlanValidationReport:
    valid: bool
    errors: tuple[str, ...]
    routes: dict[str, ValidationResult]


def build_route_plan(
    candidate: CandidateRoute,
    vehicle: PlanningVehicle,
    planning: PlanningInput,
) -> tuple[RoutePlan, tuple[Decimal, ...]]:

    spec = vehicle.spec
    sequence = candidate.node_sequence

    if spec.reload_depot_id != spec.end_depot_id:
        raise ValueError(
            "Separate reload and end depots "
            "are not supported by this solver adapter yet"
        )

    if len(sequence) < 3:
        raise ValueError("Route contains too few stops")

    if sequence[0] != spec.start_depot_id:
        raise ValueError("Incorrect start depot")

    if sequence[-1] != spec.end_depot_id:
        raise ValueError("Incorrect end depot")

    jobs_by_node = {
        job.node_id: job
        for job in planning.jobs
    }

    stops = [
        RouteStop(
            kind="start",
            node_id=spec.start_depot_id,
        )
    ]

    trip_loads = []
    current_load = Decimal("0")

    for index, node_id in enumerate(
        sequence[1:],
        start=1,
    ):

        is_last = index == len(sequence) - 1

        if is_last:

            stops.append(
                RouteStop(
                    kind="unload",
                    node_id=node_id,
                    service_minutes=UNLOAD_SERVICE_MINUTES,
                    continue_after_unload=False,
                )
            )

            trip_loads.append(current_load)

            stops.append(
                RouteStop(
                    kind="end",
                    node_id=node_id,
                )
            )

        elif node_id in jobs_by_node:

            job = jobs_by_node[node_id]

            stops.append(
                RouteStop(
                    kind="pickup",
                    node_id=node_id,
                    container_id=job.container_id,
                    pickup_liters=job.pickup_liters,
                    service_minutes=PICKUP_SERVICE_MINUTES,
                )
            )

            current_load += job.pickup_liters

        elif node_id == spec.reload_depot_id:

            stops.append(
                RouteStop(
                    kind="unload",
                    node_id=node_id,
                    service_minutes=UNLOAD_SERVICE_MINUTES,
                    continue_after_unload=True,
                )
            )

            trip_loads.append(current_load)
            current_load = Decimal("0")

        else:

            raise ValueError(
                f"Unknown or unsupported route node: {node_id}"
            )

    return (
        RoutePlan(
            vehicle_id=spec.vehicle_id,
            stops=tuple(stops),
        ),
        tuple(trip_loads),
    )


def validate_candidate(
    planning: PlanningInput,
    matrix: TravelMatrixLike,
    candidate: OptimizationResult,
) -> PlanValidationReport:

    def failure(message: str):

        return PlanValidationReport(
            valid=False,
            errors=(message,),
            routes={},
        )

    if candidate.status != "candidate_found":
        return failure("No candidate solution to validate")

    if candidate.matrix_source != matrix.source:
        return failure("Travel matrix source mismatch")

    vehicles = {
        item.spec.vehicle_id: item
        for item in planning.vehicles
    }

    if len(vehicles) != len(planning.vehicles):
        return failure("Duplicate vehicle specifications")

    expected_ids = {
        job.container_id
        for job in planning.jobs
    }

    if len(expected_ids) != len(planning.jobs):
        return failure("Duplicate collection job IDs")

    if len({
        job.node_id for job in planning.jobs
    }) != len(planning.jobs):
        return failure("Duplicate collection nodes")

    for (origin, destination), cost in matrix.costs.items():

        if (
            not isfinite(cost.distance_km)
            or not isfinite(cost.duration_minutes)
            or cost.distance_km < 0
            or cost.duration_minutes < 0
        ):
            return failure("Invalid travel matrix cost")

        if origin == destination and (
            cost.distance_km != 0
            or cost.duration_minutes != 0
        ):
            return failure("Invalid travel matrix diagonal")

    plans = []
    errors = []

    for route in candidate.routes:

        vehicle = vehicles.get(route.vehicle_id)

        if vehicle is None:
            return failure(
                f"Unknown vehicle: {route.vehicle_id}"
            )

        if route.vehicle_code != vehicle.code:
            return failure("Vehicle code mismatch")

        try:

            plan, loads = build_route_plan(
                route,
                vehicle,
                planning,
            )

        except ValueError as exc:

            return failure(str(exc))

        plans.append(plan)

        if loads != route.trip_loads_liters:

            errors.append(
                f"{vehicle.code}: reported trip loads mismatch"
            )

    domain_valid, domain_errors, results = (
        validate_collection_plan(
            plans=plans,
            vehicles={
                vehicle_id: item.spec
                for vehicle_id, item in vehicles.items()
            },
            travel_costs=matrix.costs,
            expected_container_ids=expected_ids,
        )
    )

    errors.extend(domain_errors)

    for route in candidate.routes:

        result = results.get(route.vehicle_id)

        if result is None or not result.valid:
            continue

        if not isclose(
            result.distance_km,
            route.distance_km,
            rel_tol=0,
            abs_tol=0.00051,
        ):
            errors.append(
                f"{route.vehicle_code}: distance mismatch"
            )

        if not isclose(
            result.duration_minutes,
            route.duration_minutes,
            rel_tol=0,
            abs_tol=1e-7,
        ):
            errors.append(
                f"{route.vehicle_code}: duration mismatch"
            )

        if result.trip_count != len(
            route.trip_loads_liters
        ):
            errors.append(
                f"{route.vehicle_code}: trip count mismatch"
            )

        if (
            result.served_container_ids
            != route.served_container_ids
        ):
            errors.append(
                f"{route.vehicle_code}: coverage mismatch"
            )

    return PlanValidationReport(
        valid=domain_valid and not errors,
        errors=tuple(errors),
        routes=results,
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

        raise SystemExit(1)

    for vehicle in planning.vehicles:

        if (
            vehicle.spec.reload_depot_id
            != vehicle.spec.end_depot_id
        ):

            raise SystemExit(
                "Unsupported configuration: "
                "separate reload and end depots"
            )

    coordinates = load_node_coordinates(
        required_node_ids(planning)
    )

    try:
        matrix = build_routing_matrix(coordinates)
    except RoadRoutingError as exc:
        raise SystemExit(
            f"Routing failed: {exc}. No offline fallback was attempted."
        ) from exc

    from src.route_optimizer import optimize_routes

    candidate = optimize_routes(
        planning,
        matrix,
        coordinates,
    )

    report = validate_candidate(
        planning,
        matrix,
        candidate,
    )

    print("\n=== DAWR INDEPENDENT PLAN VALIDATION ===")
    print("Solver: PyVRP")
    print(f"Matrix source: {matrix.source}")
    print(f"Candidate status: {candidate.status}")

    if not report.valid:

        print("Independent validation: FAIL")

        for error in report.errors:
            print(f"Error: {error}")

        raise SystemExit(1)

    total_distance = 0.0
    total_duration = 0.0
    total_trips = 0
    total_served = 0

    for route in candidate.routes:

        result = report.routes[route.vehicle_id]

        total_distance += result.distance_km
        total_duration += result.duration_minutes
        total_trips += result.trip_count
        total_served += len(result.served_container_ids)

        print(f"\nVehicle: {route.vehicle_code}")
        print("Route: " + " -> ".join(route.node_sequence))
        print(f"Valid: {result.valid}")
        print(f"Trips: {result.trip_count}")
        print(f"Intermediate reloads: {result.reload_count}")
        print(f"Peak load: {result.max_load_liters:.2f} L")
        print(f"Distance: {result.distance_km:.3f} km")
        print(f"Duration: {result.duration_minutes:.2f} min")

    print("\n=== VERIFIED PLAN SUMMARY ===")
    print(f"Used vehicles: {len(report.routes)}")
    print(f"Total trips: {total_trips}")
    print(f"Served containers: {total_served}")
    print(f"Total distance: {total_distance:.3f} km")
    print(f"Total duration: {total_duration:.2f} min")
    print(f"Validation errors: {len(report.errors)}")

    print("Independent validation: PASS")
    print("Global optimality proven: NO")
    print(
        "Routing data: "
        + (
            "OSRM driving road-network matrix"
            if matrix.source == "osrm_driving"
            else "offline estimate (not road-network verified)"
        )
    )
    print("Automatic fallback: DISABLED")
    print("Execution authorization: NOT GRANTED")
    print("\nDAWR PLAN VALIDATION: PASS")


if __name__ == "__main__":
    main()
