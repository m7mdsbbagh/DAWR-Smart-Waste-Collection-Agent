from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

from src.collection_policy import (
    DEFAULT_MAX_READING_AGE,
    CollectionDecision,
    CollectionMode,
    CollectionReason,
    ContainerObservation,
    coerce_collection_mode,
    evaluate_collection,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection


# Re-export the pure policy types here for compatibility with existing callers.
__all__ = [
    "CollectionDecision",
    "CollectionMode",
    "CollectionReason",
    "ContainerObservation",
    "evaluate_collection",
    "get_collection_decisions",
    "load_container_observations",
]


def load_container_observations(
    *,
    connection: Connection | None = None,
) -> tuple[ContainerObservation, ...]:
    """Load the latest observation per container from the database.

    Database and ORM dependencies are imported only when this adapter is
    called; importing the pure collection policy does not require a DB driver.
    """

    from contextlib import nullcontext

    from sqlalchemy import select, true

    from src.database import DB_SCHEMA, engine
    from src.models import Base

    containers = Base.metadata.tables[f"{DB_SCHEMA}.containers"]
    nodes = Base.metadata.tables[f"{DB_SCHEMA}.routing_nodes"]
    readings = Base.metadata.tables[f"{DB_SCHEMA}.sensor_readings"]

    latest_reading = (
        select(
            readings.c.fill_percent,
            readings.c.quality_status,
            readings.c.source,
            readings.c.measured_at,
        )
        .where(readings.c.container_id == containers.c.id)
        .order_by(
            readings.c.measured_at.desc(),
            readings.c.received_at.desc(),
            readings.c.id.desc(),
        )
        .limit(1)
        .correlate(containers)
        .lateral("latest_reading")
    )

    statement = (
        select(
            containers.c.id.label("container_id"),
            containers.c.code,
            containers.c.node_id,
            containers.c.capacity_liters,
            containers.c.collection_threshold_percent.label(
                "threshold_percent"
            ),
            containers.c.status,
            nodes.c.is_active.label("node_active"),
            latest_reading.c.fill_percent,
            latest_reading.c.quality_status,
            latest_reading.c.source,
            latest_reading.c.measured_at,
        )
        .select_from(
            containers.join(
                nodes,
                containers.c.node_id == nodes.c.node_id,
            ).outerjoin(latest_reading, true())
        )
        .order_by(containers.c.code)
    )

    manager = (
        nullcontext(connection)
        if connection is not None
        else engine.connect()
    )

    with manager as db:
        rows = db.execute(statement).mappings().all()

    return tuple(ContainerObservation(**row) for row in rows)


def get_collection_decisions(
    *,
    connection: Connection | None = None,
    now: datetime | None = None,
    mode: CollectionMode | str = CollectionMode.SIMULATION,
    max_reading_age: timedelta = DEFAULT_MAX_READING_AGE,
) -> tuple[CollectionDecision, ...]:
    selected_mode = coerce_collection_mode(mode)
    observations = load_container_observations(connection=connection)
    evaluation_time = now if now is not None else datetime.now(timezone.utc)

    return tuple(
        evaluate_collection(
            observation,
            now=evaluation_time,
            mode=selected_mode,
            max_reading_age=max_reading_age,
        )
        for observation in observations
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate DAWR collection eligibility.")
    parser.add_argument(
        "--mode",
        choices=tuple(mode.value for mode in CollectionMode),
        default=CollectionMode.SIMULATION.value,
        help="Reading-source allowlist: simulation, live, or mixed (default: simulation).",
    )
    args = parser.parse_args()
    mode = CollectionMode(args.mode)

    decisions = get_collection_decisions(mode=mode)
    eligible = [item for item in decisions if item.eligible]
    total_demand = sum(
        (
            item.estimated_liters
            for item in eligible
            if item.estimated_liters is not None
        ),
        Decimal("0"),
    )

    print("\n=== DAWR COLLECTION INTELLIGENCE ===")
    print(f"Collection data mode: {mode.value}")
    for item in decisions:
        observation = item.observation
        fill = (
            f"{observation.fill_percent:.2f}%"
            if observation.fill_percent is not None
            else "N/A"
        )
        volume = (
            f"{item.estimated_liters:.2f} L"
            if item.estimated_liters is not None
            else "N/A"
        )
        print(
            f"{observation.code} | Source: {observation.source or 'UNKNOWN'} | "
            f"Fill: {fill} | Volume: {volume} | Decision: {item.reason.value}"
        )

    print("\n=== COLLECTION SUMMARY ===")
    print(f"Total containers: {len(decisions)}")
    print(f"Eligible containers: {len(eligible)}")
    print(f"Excluded containers: {len(decisions) - len(eligible)}")
    print(f"Estimated collection demand: {total_demand:.2f} L")
    if mode == CollectionMode.MIXED:
        print("Mixed-source mode is preview-only; execution is not authorized.")


if __name__ == "__main__":
    main()
