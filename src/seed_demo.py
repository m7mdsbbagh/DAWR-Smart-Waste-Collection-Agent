
from __future__ import annotations

from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from geoalchemy2 import WKTElement
from sqlalchemy import func, select

from src.database import engine, DB_SCHEMA
from src.models import Base


# Demo scenario configuration

DEPOT_ID = "DEMO-D001"

VEHICLE_CAPACITY = 600
MAX_RELOADS = 1
SHIFT_LIMIT_MINUTES = 480
COLLECTION_THRESHOLD = 80

CONTAINERS = (
    ("C001", 300, 90, 35.002, 31.003),
    ("C002", 300, 80, 35.008, 31.001),
    ("C003", 350, 80, 35.004, 31.008),
    ("C004", 250, 84, 35.010, 31.006),
)


def stable_id(entity: str, code: str):
    return uuid5(
        NAMESPACE_URL,
        f"urn:dawr:demo:{entity}:{code}",
    )


def point(longitude: float, latitude: float):
    return WKTElement(
        f"POINT({longitude} {latitude})",
        srid=4326,
    )


def get_table(name: str):
    return Base.metadata.tables[f"{DB_SCHEMA}.{name}"]


routing_nodes = get_table("routing_nodes")
depots = get_table("depots")
containers = get_table("containers")
vehicles = get_table("vehicles")
sensor_readings = get_table("sensor_readings")


TABLES = (
    routing_nodes,
    depots,
    containers,
    vehicles,
    sensor_readings,
)

EXPECTED_COUNTS = {
    "routing_nodes": 5,
    "depots": 1,
    "containers": 4,
    "vehicles": 1,
    "sensor_readings": 4,
}


def table_counts(connection) -> dict[str, int]:
    return {
        table.name: connection.execute(
            select(func.count()).select_from(table)
        ).scalar_one()
        for table in TABLES
    }


def build_demo_rows():

    measured_at = datetime.now(timezone.utc)

    node_rows = [
        {
            "node_id": DEPOT_ID,
            "node_type": "depot",
            "location": point(35.000, 31.000),
            "is_active": True,
        }
    ]

    depot_rows = [
        {
            "node_id": DEPOT_ID,
            "node_type": "depot",
            "code": "DEMO-D001",
            "name": "DAWR Demo Collection Depot",
        }
    ]

    container_rows = []
    reading_rows = []

    for code, capacity, fill, longitude, latitude in CONTAINERS:

        node_id = f"DEMO-{code}"
        container_id = stable_id("container", code)

        node_rows.append({
            "node_id": node_id,
            "node_type": "container",
            "location": point(longitude, latitude),
            "is_active": True,
        })

        container_rows.append({
            "id": container_id,
            "code": code,
            "node_id": node_id,
            "node_type": "container",
            "capacity_liters": capacity,
            "collection_threshold_percent": COLLECTION_THRESHOLD,
            "status": "active",
        })

        reading_rows.append({
            "id": stable_id("reading", code),
            "container_id": container_id,
            "fill_percent": fill,
            "raw_distance_mm": None,
            "source": "simulated",
            "quality_status": "valid",
            "measured_at": measured_at,
            "received_at": measured_at,
        })

    vehicle_rows = [
        {
            "id": stable_id("vehicle", "V001"),
            "code": "V001",
            "capacity_liters": VEHICLE_CAPACITY,
            "max_reloads": MAX_RELOADS,
            "shift_limit_minutes": SHIFT_LIMIT_MINUTES,
            "start_depot_node_id": DEPOT_ID,
            "reload_depot_node_id": DEPOT_ID,
            "end_depot_node_id": DEPOT_ID,
            "status": "available",
        }
    ]

    return (
        (routing_nodes, node_rows),
        (depots, depot_rows),
        (containers, container_rows),
        (vehicles, vehicle_rows),
        (sensor_readings, reading_rows),
    )


def verify_demo(connection, batches) -> None:

    counts = table_counts(connection)

    if counts != EXPECTED_COUNTS:
        raise RuntimeError(
            f"Unexpected demo table counts: {counts}"
        )

    for table, expected_rows in batches:

        primary_key = next(iter(table.primary_key.columns))

        for expected in expected_rows:

            actual = connection.execute(
                select(table).where(
                    primary_key == expected[primary_key.name]
                )
            ).mappings().one_or_none()

            if actual is None:
                raise RuntimeError(
                    f"Missing demo record in {table.name}"
                )

            for field, expected_value in expected.items():

                if field in {
                    "location",
                    "measured_at",
                    "received_at",
                }:
                    continue

                if actual[field] != expected_value:
                    raise RuntimeError(
                        f"Demo mismatch: {table.name}.{field}"
                    )

    valid_readings = (
        select(
            containers.c.code,
            containers.c.capacity_liters,
            sensor_readings.c.fill_percent,
            (
                containers.c.capacity_liters
                * sensor_readings.c.fill_percent
                / 100
            ).label("pickup_liters"),
        )
        .join(
            sensor_readings,
            sensor_readings.c.container_id == containers.c.id,
        )
        .where(
            containers.c.status == "active",
            sensor_readings.c.quality_status == "valid",
            sensor_readings.c.fill_percent
            >= containers.c.collection_threshold_percent,
        )
        .order_by(containers.c.code)
    )

    rows = connection.execute(valid_readings).all()

    total_liters = sum(row.pickup_liters for row in rows)

    if len(rows) != 4 or total_liters != 1000:
        raise RuntimeError(
            "Demo collection demand does not match the scenario"
        )

    if total_liters <= VEHICLE_CAPACITY:
        raise RuntimeError(
            "Scenario does not require multiple trips"
        )

    print("\n=== DEMO SCENARIO VERIFICATION ===")

    for name, count in counts.items():
        print(f"{name}: {count}")

    print("\nEligible containers:")

    for row in rows:
        print(
            f"{row.code}: "
            f"{row.fill_percent:.0f}% full | "
            f"{row.pickup_liters:.2f} L"
        )

    print(f"\nTotal collection demand: {total_liters:.2f} L")
    print(f"Vehicle capacity: {VEHICLE_CAPACITY} L")
    print(f"Maximum intermediate reloads: {MAX_RELOADS}")


def seed_demo() -> None:

    batches = build_demo_rows()

    with engine.begin() as connection:

        counts = table_counts(connection)

        if all(count == 0 for count in counts.values()):

            for table, rows in batches:
                connection.execute(table.insert(), rows)

            status = "DEMO DATA CREATED"

        elif counts == EXPECTED_COUNTS:

            status = "EXISTING DEMO DATA VERIFIED"

        else:

            raise RuntimeError(
                "Database contains unexpected records. "
                "No existing data will be modified or deleted."
            )

        verify_demo(connection, batches)

    print(f"\n{status}")
    print("DAWR SEED: PASS")


if __name__ == "__main__":
    seed_demo()
