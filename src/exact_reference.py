from __future__ import annotations

from decimal import Decimal
from itertools import combinations, permutations
from math import isfinite
from time import perf_counter

from src.planning_input import (
    PlanningInput,
    build_planning_input,
    screen_capacity,
)

from src.dawr_domain import max_reloads_validation_error

from src.travel_matrix import (
    TravelMatrixLike,
    required_node_ids,
    load_node_coordinates,
)

from src.routing_provider import build_routing_matrix
from src.road_matrix import RoadRoutingError

from src.duration_policy import (
    PICKUP_SERVICE_SECONDS,
    UNLOAD_SERVICE_SECONDS,
    minutes_to_seconds_ceil,
    shift_limit_minutes_to_seconds,
    seconds_to_minutes,
)
from src.planning_types import CandidateRoute, OptimizationResult

from src.plan_validation import validate_candidate


MAX_REFERENCE_JOBS = 7


def duration_gap_vs_exact(
    reference: OptimizationResult,
    candidate: OptimizationResult,
) -> tuple[int, float | None]:
    """Return candidate extra seconds and gap against the exact duration objective."""
    reference_seconds = reference.total_duration_seconds
    candidate_seconds = candidate.total_duration_seconds
    difference_seconds = candidate_seconds - reference_seconds

    if difference_seconds < 0:
        raise RuntimeError(
            "Candidate duration is shorter than the exhaustive exact "
            "reference; objective/constraint parity is broken."
        )

    gap_percent = (
        difference_seconds / reference_seconds * 100
        if reference_seconds > 0
        else None
    )
    return difference_seconds, gap_percent


def solve_exact_reference(
    planning: PlanningInput,
    matrix: TravelMatrixLike,
) -> OptimizationResult:

    jobs = planning.jobs

    if not 1 <= len(jobs) <= MAX_REFERENCE_JOBS:
        raise ValueError(
            "Reference solver requires 1 to 7 jobs"
        )

    if len(planning.vehicles) != 1:
        raise ValueError(
            "Reference solver requires exactly one vehicle"
        )

    vehicle = planning.vehicles[0]
    spec = vehicle.spec

    if spec.reload_depot_id != spec.end_depot_id:
        raise ValueError(
            "Separate reload and end depots "
            "are not supported yet"
        )

    capacity = Decimal(str(spec.capacity_liters))

    if not capacity.is_finite() or capacity <= 0:
        raise ValueError("Invalid vehicle capacity")

    reload_error = max_reloads_validation_error(spec.max_reloads)
    if reload_error is not None:
        raise ValueError(reload_error)
    if spec.shift_limit_minutes <= 0:
        raise ValueError("Invalid operational limits")

    shift_limit_seconds = shift_limit_minutes_to_seconds(
        spec.shift_limit_minutes
    )

    if len({job.node_id for job in jobs}) != len(jobs):
        raise ValueError("Duplicate collection nodes")

    if len({job.container_id for job in jobs}) != len(jobs):
        raise ValueError("Duplicate collection jobs")

    depot_ids = {
        spec.start_depot_id,
        spec.reload_depot_id,
        spec.end_depot_id,
    }

    for job in jobs:

        if job.node_id in depot_ids:
            raise ValueError("Collection node overlaps depot")

        if not job.pickup_liters.is_finite():
            raise ValueError("Invalid collection volume")

        if job.pickup_liters <= 0:
            raise ValueError("Invalid collection volume")

    node_ids = required_node_ids(planning)

    if set(matrix.node_ids) != set(node_ids):
        raise ValueError("Matrix node mismatch")

    for origin in node_ids:

        for destination in node_ids:

            cost = matrix.get_cost(origin, destination)

            if (
                not isfinite(cost.distance_km)
                or not isfinite(cost.duration_minutes)
                or cost.distance_km < 0
                or cost.duration_minutes < 0
            ):
                raise ValueError("Invalid travel cost")

            if origin == destination and (
                cost.distance_km != 0
                or cost.duration_minutes != 0
            ):
                raise ValueError("Invalid matrix diagonal")

    n = len(jobs)

    max_trips = min(
        n,
        spec.max_reloads + 1,
    )

    best_route = None

    for ordered_jobs in permutations(jobs):

        for trip_count in range(1, max_trips + 1):

            for cuts in combinations(
                range(1, n),
                trip_count - 1,
            ):

                boundaries = (0, *cuts, n)

                trips = tuple(
                    ordered_jobs[start:end]
                    for start, end in zip(
                        boundaries,
                        boundaries[1:],
                    )
                )

                loads = tuple(
                    sum(
                        (
                            job.pickup_liters
                            for job in trip
                        ),
                        Decimal("0"),
                    )
                    for trip in trips
                )

                if any(load > capacity for load in loads):
                    continue

                sequence = [spec.start_depot_id]

                for index, trip in enumerate(trips):

                    sequence.extend(
                        job.node_id
                        for job in trip
                    )

                    depot = (
                        spec.end_depot_id
                        if index == trip_count - 1
                        else spec.reload_depot_id
                    )

                    sequence.append(depot)

                distance = 0.0

                duration_seconds = (
                    n * PICKUP_SERVICE_SECONDS
                    + trip_count * UNLOAD_SERVICE_SECONDS
                )

                for origin, destination in zip(
                    sequence,
                    sequence[1:],
                ):

                    cost = matrix.get_cost(
                        origin,
                        destination,
                    )

                    distance += cost.distance_km
                    duration_seconds += minutes_to_seconds_ceil(
                        cost.duration_minutes,
                        field=f"travel duration {origin!r}->{destination!r}",
                    )

                if duration_seconds > shift_limit_seconds:
                    continue

                if best_route is not None:

                    # Match the production objective: minimise duration.
                    # Node sequence is only a deterministic tie-breaker;
                    # distance is reported independently, not optimized.
                    previous_key = (
                        best_route.duration_seconds,
                        best_route.node_sequence,
                    )

                    current_key = (
                        duration_seconds,
                        tuple(sequence),
                    )

                    if current_key >= previous_key:
                        continue

                best_route = CandidateRoute(
                    vehicle_id=spec.vehicle_id,
                    vehicle_code=vehicle.code,
                    node_sequence=tuple(sequence),
                    trip_loads_liters=loads,
                    served_container_ids=tuple(
                        job.container_id
                        for job in ordered_jobs
                    ),
                    distance_km=distance,
                    duration_minutes=seconds_to_minutes(duration_seconds),
                )

    if best_route is None:

        return OptimizationResult(
            status="no_feasible_solution_found",
            routes=(),
            matrix_source=matrix.source,
            message=(
                "Exhaustive search found no feasible route"
            ),
        )

    return OptimizationResult(
        status="candidate_found",
        routes=(best_route,),
        matrix_source=matrix.source,
        message="Exhaustive reference search completed",
    )


def print_result(
    name: str,
    result: OptimizationResult,
    elapsed: float,
) -> None:

    print(f"\n=== {name} ===")
    print(f"Status: {result.status}")

    for route in result.routes:

        print("Route: " + " -> ".join(route.node_sequence))

        print(
            "Trip loads: "
            + ", ".join(
                f"{load:.2f} L"
                for load in route.trip_loads_liters
            )
        )

    print(f"Distance: {result.total_distance_km:.6f} km")
    print(f"Duration: {result.total_duration_minutes:.2f} min")
    print(f"Runtime: {elapsed:.4f} seconds")


def main() -> None:

    planning = build_planning_input()

    screen = screen_capacity(
        planning.jobs,
        planning.vehicles,
    )

    if not screen.ready:
        raise SystemExit(
            f"Planning unavailable: {screen.status}"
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

    start = perf_counter()

    exact = solve_exact_reference(
        planning,
        matrix,
    )

    exact_runtime = perf_counter() - start

    start = perf_counter()

    from src.route_optimizer import optimize_routes

    heuristic = optimize_routes(
        planning,
        matrix,
        coordinates,
    )

    heuristic_runtime = perf_counter() - start

    print("\n=== DAWR OPTIMIZATION BENCHMARK ===")

    print(f"Matrix source: {matrix.source}")
    print("Automatic fallback: DISABLED")
    print(f"Collection jobs: {len(planning.jobs)}")
    print(f"Vehicles: {len(planning.vehicles)}")

    print_result(
        "EXACT REFERENCE",
        exact,
        exact_runtime,
    )

    print_result(
        "PYVRP",
        heuristic,
        heuristic_runtime,
    )

    exact_report = validate_candidate(
        planning,
        matrix,
        exact,
    )

    heuristic_report = validate_candidate(
        planning,
        matrix,
        heuristic,
    )

    print("\n=== BENCHMARK COMPARISON ===")

    print(
        "Exact reference validation: "
        + ("PASS" if exact_report.valid else "FAIL")
    )

    print(
        "PyVRP validation: "
        + ("PASS" if heuristic_report.valid else "FAIL")
    )

    if not exact_report.valid or not heuristic_report.valid:

        for error in (
            exact_report.errors + heuristic_report.errors
        ):
            print(f"Error: {error}")

        raise SystemExit("Benchmark validation failed")

    duration_difference_seconds, duration_gap = duration_gap_vs_exact(
        exact,
        heuristic,
    )

    if duration_gap is not None:
        print(f"Duration optimality gap: {duration_gap:.4f}%")
    else:
        print("Duration optimality gap: N/A (zero reference duration)")

    print(
        "Extra modeled time: "
        f"{duration_difference_seconds / 60:.2f} vehicle-minutes"
    )

    distance_difference = (
        heuristic.total_distance_km - exact.total_distance_km
    )
    print(
        "Distance KPI delta (PyVRP - exact): "
        f"{distance_difference:+.3f} km"
    )
    print(
        "PyVRP matches exact duration objective: "
        + ("YES" if duration_difference_seconds == 0 else "NO")
    )

    print(
        "Routing data: "
        + (
            "OSRM driving road-network matrix"
            if matrix.source == "osrm_driving"
            else "offline estimate (not road-network verified)"
        )
    )
    print("DAWR BENCHMARK: PASS")


if __name__ == "__main__":
    main()
