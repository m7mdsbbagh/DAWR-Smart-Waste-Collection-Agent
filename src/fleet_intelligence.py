from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from src.planning_input import vehicle_exclusion_reason


@dataclass(frozen=True, slots=True)
class FleetVehicleRecord:
    code: str
    operational_status: str
    capacity_liters: Decimal | None
    max_reloads: int | None
    shift_limit_minutes: int | None
    start_depot_node_id: str
    reload_depot_node_id: str
    end_depot_node_id: str
    start_depot_active: bool
    reload_depot_active: bool
    end_depot_active: bool
    eligible_for_planning: bool
    exclusion_reason: str | None


@dataclass(frozen=True, slots=True)
class FleetOverviewSummary:
    total_vehicles: int
    eligible_vehicles: int
    excluded_vehicles: int
    registered_capacity_liters: Decimal | None
    eligible_one_trip_capacity_liters: Decimal
    capacity_data_complete: bool


@dataclass(frozen=True, slots=True)
class FleetSnapshot:
    captured_at: datetime
    isolation_level: str
    read_only: bool
    summary: FleetOverviewSummary
    vehicles: tuple[FleetVehicleRecord, ...]


def _as_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _as_integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _vehicle_from_row(row: Mapping[str, Any]) -> FleetVehicleRecord:
    raw_status = row.get("operational_status")
    status_is_valid = isinstance(raw_status, str) and raw_status in {
        "available", "in_service", "maintenance", "disabled"
    }
    status = raw_status if status_is_valid else "unknown"
    capacity = _as_decimal(row.get("capacity_liters"))
    max_reloads = _as_integer(row.get("max_reloads"))
    shift_limit = _as_integer(row.get("shift_limit_minutes"))
    start_active = row.get("start_depot_active") is True
    reload_active = row.get("reload_depot_active") is True
    end_active = row.get("end_depot_active") is True

    if not status_is_valid:
        exclusion_reason = "invalid_status"
    else:
        exclusion_reason = vehicle_exclusion_reason(
            status=status,
            capacity=capacity if capacity is not None else Decimal("NaN"),
            max_reloads=max_reloads if max_reloads is not None else -1,
            shift_limit_minutes=shift_limit if shift_limit is not None else 0,
            start_active=start_active,
            reload_active=reload_active,
            end_active=end_active,
        )

    return FleetVehicleRecord(
        code=str(row.get("code") or "UNKNOWN"),
        operational_status=status,
        capacity_liters=capacity,
        max_reloads=max_reloads,
        shift_limit_minutes=shift_limit,
        start_depot_node_id=str(row.get("start_depot_node_id") or ""),
        reload_depot_node_id=str(row.get("reload_depot_node_id") or ""),
        end_depot_node_id=str(row.get("end_depot_node_id") or ""),
        start_depot_active=start_active,
        reload_depot_active=reload_active,
        end_depot_active=end_active,
        eligible_for_planning=exclusion_reason is None,
        exclusion_reason=exclusion_reason,
    )


def build_fleet_snapshot(
    rows: Sequence[Mapping[str, Any]],
    *,
    captured_at: datetime,
    isolation_level: str,
    read_only: bool,
) -> FleetSnapshot:
    """Build a validated fleet view from rows captured in one DB snapshot."""
    if not isinstance(captured_at, datetime) or captured_at.utcoffset() is None:
        raise RuntimeError("Fleet snapshot timestamp must be timezone-aware")
    if isolation_level.strip().lower() != "repeatable read":
        raise RuntimeError("Fleet snapshot requires REPEATABLE READ isolation")
    if read_only is not True:
        raise RuntimeError("Fleet snapshot requires a READ ONLY transaction")

    vehicles = tuple(
        _vehicle_from_row(row)
        for row in rows
    )
    eligible = tuple(item for item in vehicles if item.eligible_for_planning)
    capacity_values = tuple(item.capacity_liters for item in vehicles)
    capacity_complete = all(
        value is not None and value > 0
        for value in capacity_values
    )
    registered_capacity = (
        sum((value for value in capacity_values if value is not None), Decimal("0"))
        if capacity_complete else None
    )
    eligible_capacity = sum(
        (item.capacity_liters or Decimal("0") for item in eligible),
        Decimal("0"),
    )
    summary = FleetOverviewSummary(
        total_vehicles=len(vehicles),
        eligible_vehicles=len(eligible),
        excluded_vehicles=len(vehicles) - len(eligible),
        registered_capacity_liters=registered_capacity,
        eligible_one_trip_capacity_liters=eligible_capacity,
        capacity_data_complete=capacity_complete,
    )
    return FleetSnapshot(
        captured_at=captured_at,
        isolation_level="repeatable read",
        read_only=True,
        summary=summary,
        vehicles=vehicles,
    )


def capture_fleet_snapshot() -> FleetSnapshot:
    """Capture the registered fleet in one read-only REPEATABLE READ transaction."""
    from sqlalchemy import select

    from src.database import DB_SCHEMA, engine
    from src.models import Base

    vehicles = Base.metadata.tables[f"{DB_SCHEMA}.vehicles"]
    nodes = Base.metadata.tables[f"{DB_SCHEMA}.routing_nodes"]
    start_node = nodes.alias("fleet_start_node")
    reload_node = nodes.alias("fleet_reload_node")
    end_node = nodes.alias("fleet_end_node")

    statement = (
        select(
            vehicles.c.code,
            vehicles.c.status.label("operational_status"),
            vehicles.c.capacity_liters,
            vehicles.c.max_reloads,
            vehicles.c.shift_limit_minutes,
            vehicles.c.start_depot_node_id,
            vehicles.c.reload_depot_node_id,
            vehicles.c.end_depot_node_id,
            start_node.c.is_active.label("start_depot_active"),
            reload_node.c.is_active.label("reload_depot_active"),
            end_node.c.is_active.label("end_depot_active"),
        )
        .select_from(
            vehicles.join(
                start_node,
                vehicles.c.start_depot_node_id == start_node.c.node_id,
            ).join(
                reload_node,
                vehicles.c.reload_depot_node_id == reload_node.c.node_id,
            ).join(
                end_node,
                vehicles.c.end_depot_node_id == end_node.c.node_id,
            )
        )
        .order_by(vehicles.c.code)
    )

    with engine.connect() as raw_connection:
        connection = raw_connection.execution_options(
            isolation_level="REPEATABLE READ"
        )
        with connection.begin():
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            captured_at, isolation, read_only_setting = connection.exec_driver_sql(
                """
                SELECT
                    transaction_timestamp(),
                    current_setting('transaction_isolation'),
                    current_setting('transaction_read_only')
                """
            ).one()
            rows = connection.execute(statement).mappings().all()

    return build_fleet_snapshot(
        rows,
        captured_at=captured_at,
        isolation_level=str(isolation),
        read_only=str(read_only_setting).strip().lower() == "on",
    )
