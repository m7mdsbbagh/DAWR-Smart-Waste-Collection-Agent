from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from src.planning_input import (
    PlanningInput,
    build_planning_input,
    screen_capacity,
)
from src.collection_policy import (
    CollectionMode,
    CollectionReason,
    coerce_collection_mode,
)

from src.travel_matrix import (
    NodeCoordinate,
    TravelMatrix,
    TravelMatrixLike,
    required_node_ids,
    load_node_coordinates,
    build_estimated_matrix,
)

from src.routing_provider import (
    build_routing_matrix,
    resolve_live_osrm_base_url,
    resolve_routing_mode,
)
from src.road_matrix import RoadRoutingError

from src.planning_types import OptimizationResult
from src.route_optimizer import optimize_routes

from src.exact_reference import (
    MAX_REFERENCE_JOBS,
    solve_exact_reference,
)

from src.plan_validation import (
    PlanValidationReport,
    validate_candidate,
)


MatrixProvider = Callable[
    [PlanningInput],
    tuple[TravelMatrixLike, tuple[NodeCoordinate, ...]],
]


@dataclass(frozen=True, slots=True)
class PlanningSnapshot:
    captured_at: datetime
    planning: PlanningInput
    coordinates: tuple[NodeCoordinate, ...]
    isolation_level: str
    read_only: bool


@dataclass(frozen=True, slots=True)
class PlanningOutcome:
    status: str
    solver: str | None = None
    candidate: OptimizationResult | None = None
    validation: PlanValidationReport | None = None
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:

        return (
            self.status == "validated_plan"
            and self.validation is not None
            and self.validation.valid
        )

    @property
    def optimality_proven(self) -> bool:

        return (
            self.valid
            and self.solver == "exact_reference"
        )


def capture_planning_snapshot(
    *,
    collection_mode: CollectionMode | str = CollectionMode.SIMULATION,
) -> PlanningSnapshot:

    mode = coerce_collection_mode(collection_mode)
    from src.database import engine

    with engine.connect() as connection:

        connection = connection.execution_options(
            isolation_level="REPEATABLE READ"
        )

        with connection.begin():

            connection.exec_driver_sql(
                "SET TRANSACTION READ ONLY"
            )

            captured_at, isolation, read_only = (
                connection.exec_driver_sql(
                    """
                    SELECT
                        transaction_timestamp(),
                        current_setting('transaction_isolation'),
                        current_setting('transaction_read_only')
                    """
                ).one()
            )

            if isolation != "repeatable read":
                raise RuntimeError(
                    "Planning snapshot requires REPEATABLE READ"
                )

            if read_only != "on":
                raise RuntimeError(
                    "Planning snapshot requires READ ONLY"
                )

            if captured_at.utcoffset() is None:
                raise RuntimeError(
                    "Snapshot timestamp must be timezone-aware"
                )

            planning = build_planning_input(
                connection=connection,
                now=captured_at,
                collection_mode=mode,
            )

            screen = screen_capacity(
                planning.jobs,
                planning.vehicles,
            )

            coordinates = ()

            if screen.ready:
                coordinates = load_node_coordinates(
                    required_node_ids(planning),
                    connection=connection,
                )

            snapshot = PlanningSnapshot(
                captured_at=captured_at,
                planning=planning,
                coordinates=coordinates,
                isolation_level=isolation,
                read_only=True,
            )

    return snapshot


def select_solver(planning: PlanningInput) -> str:

    if (
        len(planning.vehicles) == 1
        and 1 <= len(planning.jobs) <= MAX_REFERENCE_JOBS
    ):
        return "exact_reference"

    return "pyvrp"


def load_estimated_matrix(
    planning: PlanningInput,
) -> tuple[TravelMatrix, tuple[NodeCoordinate, ...]]:
    """Legacy helper for standalone diagnostics."""

    coordinates = load_node_coordinates(
        required_node_ids(planning)
    )

    return build_estimated_matrix(coordinates), coordinates


def generate_plan(
    planning: PlanningInput,
    *,
    matrix_provider: MatrixProvider,
    solver_runtime_seconds: float | None = None,
) -> PlanningOutcome:

    provenance_excluded = sum(
        decision.reason in {
            CollectionReason.SOURCE_NOT_ALLOWED,
            CollectionReason.INVALID_SOURCE,
        }
        for decision in planning.decisions
    )
    warnings = []
    if provenance_excluded:
        warnings.append(
            f"{provenance_excluded} collection observation(s) were excluded "
            f"by the {planning.collection_mode.value!r} source policy"
        )
    if planning.collection_mode == CollectionMode.MIXED:
        warnings.append(
            "Mixed-source planning is preview-only; no operational execution is authorized"
        )

    if not planning.jobs and provenance_excluded:
        return PlanningOutcome(
            status="blocked_by_data_provenance",
            reasons=(
                "Collection-threshold observations exist, but none has a "
                f"source allowed by {planning.collection_mode.value!r} mode",
            ),
            warnings=tuple(warnings),
        )

    screen = screen_capacity(
        planning.jobs,
        planning.vehicles,
    )

    if not screen.ready:

        return PlanningOutcome(
            status=screen.status,
            reasons=screen.blockers,
            warnings=tuple(warnings),
        )

    unsupported_vehicles = tuple(
        vehicle.code
        for vehicle in planning.vehicles
        if (
            vehicle.spec.reload_depot_id
            != vehicle.spec.end_depot_id
        )
    )

    if unsupported_vehicles:

        return PlanningOutcome(
            status="unsupported_configuration",
            reasons=tuple(
                f"Separate reload and end depots: {code}"
                for code in unsupported_vehicles
            ),
            warnings=tuple(warnings),
        )

    solver = select_solver(planning)

    matrix, coordinates = matrix_provider(planning)

    if solver == "exact_reference":

        candidate = solve_exact_reference(
            planning,
            matrix,
        )

    else:

        optimizer_options = (
            {}
            if solver_runtime_seconds is None
            else {"runtime_seconds": solver_runtime_seconds}
        )
        candidate = optimize_routes(
            planning,
            matrix,
            coordinates,
            **optimizer_options,
        )

    if candidate.status != "candidate_found":

        status = candidate.status

        if (
            solver == "exact_reference"
            and status == "no_feasible_solution_found"
        ):
            status = "no_feasible_solution"

        return PlanningOutcome(
            status=status,
            solver=solver,
            candidate=candidate,
            reasons=(
                (candidate.message,)
                if candidate.message
                else ()
            ),
            warnings=tuple(warnings),
        )

    validation = validate_candidate(
        planning,
        matrix,
        candidate,
    )

    if not validation.valid:

        return PlanningOutcome(
            status="validation_failed",
            solver=solver,
            candidate=candidate,
            validation=validation,
            reasons=validation.errors,
            warnings=tuple(warnings),
        )

    return PlanningOutcome(
        status="validated_plan",
        solver=solver,
        candidate=candidate,
        validation=validation,
        warnings=tuple(warnings),
    )


def generate_plan_from_snapshot(
    snapshot: PlanningSnapshot,
    *,
    routing_mode: str | None = None,
) -> PlanningOutcome:
    """Plan from captured data using the explicitly selected routing source."""

    def snapshot_provider(planning: PlanningInput):

        coordinates = snapshot.coordinates

        expected = set(required_node_ids(planning))
        actual = {node.node_id for node in coordinates}

        if expected != actual:
            raise ValueError(
                "Snapshot routing node mismatch"
            )

        selected_mode = resolve_routing_mode(routing_mode)
        routing_options = {"mode": selected_mode}
        if (
            planning.collection_mode == CollectionMode.LIVE
            and selected_mode == "osrm_driving"
        ):
            # LIVE coordinates must never inherit the generic public OSRM
            # default. The same explicit privacy boundary is used by AgentSession.
            routing_options["osrm_base_url"] = resolve_live_osrm_base_url()

        matrix = build_routing_matrix(
            coordinates,
            **routing_options,
        )

        return matrix, coordinates

    try:
        return generate_plan(
            snapshot.planning,
            matrix_provider=snapshot_provider,
        )
    except RoadRoutingError as exc:
        return PlanningOutcome(
            status="routing_failed",
            reasons=(str(exc),),
        )


def plan_current_state(
    *,
    routing_mode: str | None = None,
    collection_mode: CollectionMode | str = CollectionMode.SIMULATION,
) -> tuple[
    PlanningSnapshot,
    PlanningOutcome,
]:

    snapshot = capture_planning_snapshot(
        collection_mode=collection_mode,
    )

    # The database transaction is closed before any OSRM network request.
    outcome = generate_plan_from_snapshot(
        snapshot,
        routing_mode=routing_mode,
    )

    return snapshot, outcome


def main() -> None:
    import argparse
    from collections import Counter

    parser = argparse.ArgumentParser(description="Run a DAWR planning preview.")
    parser.add_argument(
        "--collection-mode",
        choices=tuple(mode.value for mode in CollectionMode),
        default=CollectionMode.SIMULATION.value,
        help="Reading-source allowlist (default: simulation).",
    )
    args = parser.parse_args()
    collection_mode = CollectionMode(args.collection_mode)

    routing_mode = resolve_routing_mode()
    snapshot, outcome = plan_current_state(
        routing_mode=routing_mode,
        collection_mode=collection_mode,
    )

    planning = snapshot.planning

    print("\n=== DAWR PLANNING SNAPSHOT ===")
    print(f"Captured at: {snapshot.captured_at.isoformat()}")
    print(f"Isolation: {snapshot.isolation_level}")
    print(f"Read-only: {snapshot.read_only}")
    print(f"Captured coordinates: {len(snapshot.coordinates)}")
    print("Snapshot transaction: CLOSED")
    print("DAWR SNAPSHOT: PASS")

    print("\n=== DAWR ADAPTIVE PLANNING SERVICE ===")
    print(f"Collection data mode: {planning.collection_mode.value}")
    print(f"Collection jobs: {len(planning.jobs)}")
    source_counts = Counter(job.source for job in planning.jobs)
    if source_counts:
        print(
            "Eligible job sources: "
            + ", ".join(f"{source}={count}" for source, count in sorted(source_counts.items()))
        )
    print(f"Available vehicles: {len(planning.vehicles)}")
    print(f"Routing mode: {routing_mode}")
    print(f"Selected solver: {outcome.solver or 'NONE'}")
    print(f"Status: {outcome.status}")

    if not outcome.valid:

        for warning in outcome.warnings:
            print(f"Warning: {warning}")
        for reason in outcome.reasons:
            print(f"Reason: {reason}")

        if outcome.status == "routing_failed":
            print("Automatic offline fallback: DISABLED")

        print("Execution authorization: NOT GRANTED")

        if outcome.status == "no_collection_required":
            return

        raise SystemExit(1)

    for warning in outcome.warnings:
        print(f"Warning: {warning}")

    candidate = outcome.candidate
    validation = outcome.validation

    assert candidate is not None
    assert validation is not None

    print(f"Matrix source: {candidate.matrix_source}")

    total_trips = 0
    total_served = 0

    for route in candidate.routes:

        verified = validation.routes[route.vehicle_id]

        total_trips += verified.trip_count
        total_served += len(verified.served_container_ids)

        print(f"\nVehicle: {route.vehicle_code}")
        print("Route: " + " -> ".join(route.node_sequence))

        for index, load in enumerate(
            route.trip_loads_liters,
            start=1,
        ):
            print(f"Trip {index} load: {load:.2f} L")

        print(f"Peak load: {verified.max_load_liters:.2f} L")
        print(f"Intermediate reloads: {verified.reload_count}")

    print("\n=== VALIDATED PLANNING SUMMARY ===")
    print(f"Used vehicles: {len(candidate.routes)}")
    print(f"Served containers: {total_served}")
    print(f"Total trips: {total_trips}")
    print(f"Total distance: {candidate.total_distance_km:.6f} km")
    print(f"Total duration: {candidate.total_duration_minutes:.2f} min")
    print(f"Validation errors: {len(validation.errors)}")
    print("Independent validation: PASS")

    print(
        "Optimality proven within current model: "
        + ("YES" if outcome.optimality_proven else "NO")
    )

    if candidate.matrix_source == "osrm_driving":
        print("Routing data: OSRM driving road-network matrix")
    else:
        print("Routing data: offline estimate (not road-network verified)")

    print("Automatic fallback: DISABLED")
    print("Execution authorization: NOT GRANTED")
    print("\nDAWR PLANNING SERVICE: PASS")


if __name__ == "__main__":
    main()
