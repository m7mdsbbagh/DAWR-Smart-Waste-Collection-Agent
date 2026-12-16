from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.engine import Connection

from src.dawr_domain import VehicleSpec, max_reloads_validation_error
from src.collection_policy import (
    CollectionDecision,
    CollectionMode,
    SUPPORTED_READING_SOURCES,
    allowed_sources_for_mode,
    coerce_collection_mode,
)


@dataclass(frozen=True, slots=True)
class CollectionJob:
    container_id: str
    code: str
    node_id: str
    pickup_liters: Decimal
    # Synthetic in-memory fixtures default to simulated; DB-backed jobs set
    # this explicitly from the source field of the accepted sensor reading.
    source: str = "simulated"

    def __post_init__(self) -> None:
        if not isinstance(self.source, str) or self.source not in SUPPORTED_READING_SOURCES:
            raise ValueError(f"Unsupported collection-job source: {self.source!r}")


@dataclass(frozen=True, slots=True)
class PlanningVehicle:
    code: str
    spec: VehicleSpec


@dataclass(frozen=True, slots=True)
class ExcludedVehicle:
    code: str
    reason: str


@dataclass(frozen=True, slots=True)
class PlanningInput:
    jobs: tuple[CollectionJob, ...]
    vehicles: tuple[PlanningVehicle, ...]
    excluded_vehicles: tuple[ExcludedVehicle, ...]
    decisions: tuple[CollectionDecision, ...]
    collection_mode: CollectionMode = CollectionMode.SIMULATION

    def __post_init__(self) -> None:
        mode = coerce_collection_mode(self.collection_mode)
        object.__setattr__(self, "collection_mode", mode)
        allowed_sources = allowed_sources_for_mode(mode)

        for vehicle in self.vehicles:
            reload_error = max_reloads_validation_error(
                vehicle.spec.max_reloads
            )
            if reload_error is not None:
                raise ValueError(
                    f"Vehicle {vehicle.code!r}: {reload_error}"
                )

        for job in self.jobs:
            if job.source not in allowed_sources:
                raise ValueError(
                    f"Job {job.code!r} source {job.source!r} is not allowed "
                    f"in collection mode {mode.value!r}"
                )

        for decision in self.decisions:
            if decision.mode != mode:
                raise ValueError(
                    "Planning decisions and PlanningInput must use the same "
                    "collection mode"
                )

        if mode != CollectionMode.SIMULATION and self.jobs:
            eligible_by_id = {
                str(decision.observation.container_id): decision
                for decision in self.decisions
                if decision.eligible
            }
            for job in self.jobs:
                decision = eligible_by_id.get(job.container_id)
                if (
                    decision is None
                    or decision.observation.source != job.source
                ):
                    raise ValueError(
                        f"Non-simulation job {job.code!r} must be backed by "
                        "a matching eligible CollectionDecision"
                    )


@dataclass(frozen=True, slots=True)
class CapacityScreen:
    status: str
    total_demand_liters: Decimal
    theoretical_capacity_liters: Decimal
    blockers: tuple[str, ...]

    @property
    def ready(self) -> bool:
        return self.status == "ready_for_optimization"


def build_collection_jobs(
    decisions: tuple[CollectionDecision, ...],
    *,
    collection_mode: CollectionMode | str = CollectionMode.SIMULATION,
) -> tuple[CollectionJob, ...]:

    mode = coerce_collection_mode(collection_mode)
    allowed_sources = allowed_sources_for_mode(mode)
    jobs = []

    for decision in decisions:

        if decision.mode != mode:
            raise ValueError(
                "Collection decision mode does not match planning mode"
            )

        if not decision.eligible:
            continue

        volume = decision.estimated_liters

        if volume is None or not volume.is_finite():
            raise ValueError("Invalid collection volume")

        if volume < 0:
            raise ValueError("Negative collection volume")

        if volume == 0:
            continue

        observation = decision.observation
        if (
            not isinstance(observation.source, str)
            or observation.source not in allowed_sources
        ):
            # Defense in depth: never trust an eligible flag alone when
            # translating policy decisions into solver jobs.
            raise ValueError(
                f"Observation source {observation.source!r} is not allowed "
                f"in collection mode {mode.value!r}"
            )

        jobs.append(
            CollectionJob(
                container_id=str(observation.container_id),
                code=observation.code,
                node_id=observation.node_id,
                pickup_liters=volume,
                source=observation.source,
            )
        )

    return tuple(jobs)


def vehicle_exclusion_reason(
    *,
    status: str,
    capacity: Decimal,
    max_reloads: int,
    shift_limit_minutes: int,
    start_active: bool,
    reload_active: bool,
    end_active: bool,
) -> str | None:

    if status != "available":
        return f"vehicle_{status}"

    if not capacity.is_finite() or capacity <= 0:
        return "invalid_capacity"

    if (
        max_reloads_validation_error(max_reloads) is not None
        or shift_limit_minutes <= 0
    ):
        return "invalid_operational_limits"

    if not start_active:
        return "start_depot_inactive"

    if not reload_active:
        return "reload_depot_inactive"

    if not end_active:
        return "end_depot_inactive"

    return None


def load_planning_vehicles(
    *,
    connection: Connection | None = None,
) -> tuple[
    tuple[PlanningVehicle, ...],
    tuple[ExcludedVehicle, ...],
]:

    from src.database import engine, DB_SCHEMA
    from src.models import Base

    vehicles = Base.metadata.tables[f"{DB_SCHEMA}.vehicles"]
    nodes = Base.metadata.tables[f"{DB_SCHEMA}.routing_nodes"]

    start_node = nodes.alias("start_node")
    reload_node = nodes.alias("reload_node")
    end_node = nodes.alias("end_node")

    statement = (
        select(
            vehicles.c.id,
            vehicles.c.code,
            vehicles.c.status,
            vehicles.c.capacity_liters,
            vehicles.c.max_reloads,
            vehicles.c.shift_limit_minutes,
            vehicles.c.start_depot_node_id,
            vehicles.c.reload_depot_node_id,
            vehicles.c.end_depot_node_id,
            start_node.c.is_active.label("start_active"),
            reload_node.c.is_active.label("reload_active"),
            end_node.c.is_active.label("end_active"),
        )
        .select_from(
            vehicles.join(
                start_node,
                vehicles.c.start_depot_node_id
                == start_node.c.node_id,
            )
            .join(
                reload_node,
                vehicles.c.reload_depot_node_id
                == reload_node.c.node_id,
            )
            .join(
                end_node,
                vehicles.c.end_depot_node_id
                == end_node.c.node_id,
            )
        )
        .order_by(vehicles.c.code)
    )

    manager = (
        nullcontext(connection)
        if connection is not None
        else engine.connect()
    )

    with manager as db:
        rows = db.execute(statement).mappings().all()

    available = []
    excluded = []

    for row in rows:

        reason = vehicle_exclusion_reason(
            status=row["status"],
            capacity=row["capacity_liters"],
            max_reloads=row["max_reloads"],
            shift_limit_minutes=row["shift_limit_minutes"],
            start_active=row["start_active"],
            reload_active=row["reload_active"],
            end_active=row["end_active"],
        )

        if reason is not None:
            excluded.append(
                ExcludedVehicle(
                    code=row["code"],
                    reason=reason,
                )
            )
            continue

        spec = VehicleSpec(
            vehicle_id=str(row["id"]),
            capacity_liters=float(row["capacity_liters"]),
            max_reloads=row["max_reloads"],
            shift_limit_minutes=row["shift_limit_minutes"],
            start_depot_id=row["start_depot_node_id"],
            reload_depot_id=row["reload_depot_node_id"],
            end_depot_id=row["end_depot_node_id"],
        )

        available.append(
            PlanningVehicle(
                code=row["code"],
                spec=spec,
            )
        )

    return tuple(available), tuple(excluded)


def build_planning_input(
    *,
    connection: Connection | None = None,
    now: datetime | None = None,
    collection_mode: CollectionMode | str = CollectionMode.SIMULATION,
) -> PlanningInput:

    from src.collection_intelligence import get_collection_decisions

    mode = coerce_collection_mode(collection_mode)
    decisions = get_collection_decisions(
        connection=connection,
        now=now,
        mode=mode,
    )

    jobs = build_collection_jobs(
        decisions,
        collection_mode=mode,
    )

    vehicles, excluded = load_planning_vehicles(
        connection=connection
    )

    return PlanningInput(
        jobs=jobs,
        vehicles=vehicles,
        excluded_vehicles=excluded,
        decisions=decisions,
        collection_mode=mode,
    )


def screen_capacity(
    jobs: tuple[CollectionJob, ...],
    vehicles: tuple[PlanningVehicle, ...],
) -> CapacityScreen:

    total_demand = sum(
        (job.pickup_liters for job in jobs),
        Decimal("0"),
    )

    capacities = [
        Decimal(str(vehicle.spec.capacity_liters))
        for vehicle in vehicles
    ]

    theoretical_capacity = sum(
        (
            capacity * (vehicle.spec.max_reloads + 1)
            for vehicle, capacity in zip(vehicles, capacities)
        ),
        Decimal("0"),
    )

    blockers = []

    if not jobs:
        status = "no_collection_required"

    elif not vehicles:
        status = "blocked"
        blockers.append("no_available_vehicles")

    else:

        largest_vehicle = max(capacities)

        for job in jobs:

            if job.pickup_liters > largest_vehicle:
                blockers.append(
                    f"container_exceeds_vehicle_capacity:{job.code}"
                )

        if total_demand > theoretical_capacity:
            blockers.append(
                "insufficient_total_collection_capacity"
            )

        status = (
            "blocked" if blockers
            else "ready_for_optimization"
        )

    return CapacityScreen(
        status=status,
        total_demand_liters=total_demand,
        theoretical_capacity_liters=theoretical_capacity,
        blockers=tuple(blockers),
    )


def main() -> None:

    planning = build_planning_input()

    screen = screen_capacity(
        planning.jobs,
        planning.vehicles,
    )

    print("\n=== DAWR PLANNING INPUT ===")
    print(f"Collection jobs: {len(planning.jobs)}")

    for job in planning.jobs:
        print(f"  {job.code}: {job.pickup_liters:.2f} L")

    print(f"\nAvailable vehicles: {len(planning.vehicles)}")

    for vehicle in planning.vehicles:

        spec = vehicle.spec

        print(
            f"  {vehicle.code} | "
            f"Capacity: {spec.capacity_liters:.2f} L | "
            f"Max reloads: {spec.max_reloads} | "
            f"Shift: {spec.shift_limit_minutes} min"
        )

        print(f"    Start: {spec.start_depot_id}")
        print(f"    Reload: {spec.reload_depot_id}")
        print(f"    End: {spec.end_depot_id}")

    print(f"\nExcluded vehicles: {len(planning.excluded_vehicles)}")

    for vehicle in planning.excluded_vehicles:
        print(f"  {vehicle.code}: {vehicle.reason}")

    print("\n=== CAPACITY SCREENING ===")
    print(f"Total demand: {screen.total_demand_liters:.2f} L")
    print(f"Theoretical capacity: {screen.theoretical_capacity_liters:.2f} L")
    print(f"Status: {screen.status}")

    for blocker in screen.blockers:
        print(f"Blocker: {blocker}")

    if screen.ready:
        print("PLANNING INPUT: READY")
        print("Route feasibility is not yet verified.")


if __name__ == "__main__":
    main()
