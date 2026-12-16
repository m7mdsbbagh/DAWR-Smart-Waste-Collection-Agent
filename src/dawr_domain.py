"""Solver-independent validation for DAWR collection routes.

This module validates a proposed route. It does not optimize routes and does not
call an AI model. Capacities are expressed in litres; duration inputs and public
results are in minutes, while feasibility is accumulated in canonical seconds.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from math import isfinite
from sys import float_info
from typing import Mapping, Sequence

from src.duration_policy import (
    SECONDS_PER_MINUTE,
    minutes_to_seconds_ceil,
    seconds_to_minutes,
    shift_limit_minutes_to_seconds,
)


@dataclass(frozen=True, slots=True)
class NodeCoordinate:
    """Validated geographic coordinate for a routing node.

    Coordinates are stored in longitude/latitude order (WGS84 degrees).
    This value object is deliberately independent of database access.
    """

    node_id: str
    longitude: float
    latitude: float

    def __post_init__(self) -> None:
        if not self.node_id:
            raise ValueError("Missing node ID")

        if not isfinite(self.longitude):
            raise ValueError("Invalid longitude")

        if not isfinite(self.latitude):
            raise ValueError("Invalid latitude")

        if not -180 <= self.longitude <= 180:
            raise ValueError("Longitude outside valid range")

        if not -90 <= self.latitude <= 90:
            raise ValueError("Latitude outside valid range")


@dataclass(frozen=True)
class VehicleSpec:
    vehicle_id: str
    capacity_liters: int | float | Decimal
    max_reloads: int
    shift_limit_minutes: int
    start_depot_id: str
    reload_depot_id: str
    end_depot_id: str


@dataclass(frozen=True)
class RouteStop:
    kind: str
    node_id: str
    service_minutes: int = 0
    container_id: str | None = None
    pickup_liters: int | float | Decimal = 0.0
    continue_after_unload: bool = False


@dataclass(frozen=True)
class TravelCost:
    distance_km: float
    duration_minutes: float


@dataclass(frozen=True)
class RoutePlan:
    vehicle_id: str
    stops: Sequence[RouteStop]


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    errors: tuple[str, ...]
    distance_km: float
    duration_minutes: float
    trip_count: int
    reload_count: int
    max_load_liters: float
    served_container_ids: tuple[str, ...]

    @property
    def duration_seconds(self) -> int:
        """Return the canonical whole-second duration used for validation."""
        seconds = self.duration_minutes * SECONDS_PER_MINUTE
        if not isfinite(seconds):
            raise ValueError("Validated route duration is not representable in seconds")
        return int(round(seconds))


def _is_finite_number(value: object) -> bool:
    """Return whether a value is a finite int/float (excluding booleans)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False

    try:
        return isfinite(value)
    except OverflowError:
        return False


def _is_finite_volume(value: object) -> bool:
    """Return whether a volume is a finite decimal-compatible number."""
    if isinstance(value, bool):
        return False
    if isinstance(value, Decimal):
        return value.is_finite()
    return _is_finite_number(value)


def _volume_decimal(value: int | float | Decimal) -> Decimal:
    """Convert a volume to its human-authored decimal value without float math."""
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _volume_precision(values: Sequence[Decimal], addition_count: int) -> int:
    """Choose enough Decimal precision for an exact sum of route volumes.

    Database-derived values are small, but the domain validator also accepts
    standalone values. Deriving precision from integer/fractional digits avoids
    silently rounding a valid sum under the process-wide Decimal context.
    """
    integer_digits = 1
    fractional_digits = 0

    for value in values:
        if value.is_zero():
            continue
        integer_digits = max(integer_digits, value.adjusted() + 1)
        fractional_digits = max(
            fractional_digits,
            max(0, -value.as_tuple().exponent),
        )

    carry_digits = len(str(max(1, addition_count)))
    return max(28, integer_digits + fractional_digits + carry_digits + 2)


def _add_volumes_exactly(
    current: Decimal,
    pickup: Decimal,
    *,
    precision: int,
) -> Decimal:
    """Add two non-negative volumes without Decimal-context rounding."""
    with localcontext() as context:
        context.prec = precision
        return current + pickup


def max_reloads_validation_error(value: object) -> str | None:
    """Return a domain error when a reload limit is not a non-negative int.

    Reloads are a discrete count, not a continuous numeric quantity. In
    particular, ``1.0`` and ``True`` must not be accepted as one reload.
    """
    if isinstance(value, bool):
        return "max_reloads must be an integer."
    if isinstance(value, float) and not isfinite(value):
        return "max_reloads must be finite."
    if not isinstance(value, int):
        return "max_reloads must be an integer."
    if value < 0:
        return "max_reloads cannot be negative."
    return None


def validate_route(
    plan: RoutePlan,
    vehicle: VehicleSpec,
    travel_costs: Mapping[tuple[str, str], TravelCost],
) -> ValidationResult:
    """Validate one truck's route, including collection, unloading and shift time."""
    errors: list[str] = []

    if plan.vehicle_id != vehicle.vehicle_id:
        errors.append("Route vehicle_id does not match the vehicle specification.")

    capacity_is_valid = _is_finite_volume(vehicle.capacity_liters)
    if not capacity_is_valid:
        errors.append("Vehicle capacity must be finite.")
    elif vehicle.capacity_liters <= 0:
        errors.append("Vehicle capacity must be greater than zero.")
        capacity_is_valid = False

    capacity_liters = (
        _volume_decimal(vehicle.capacity_liters)
        if capacity_is_valid
        else None
    )

    max_reloads_error = max_reloads_validation_error(vehicle.max_reloads)
    max_reloads_is_valid = max_reloads_error is None
    if max_reloads_error is not None:
        errors.append(max_reloads_error)

    shift_limit_is_valid = _is_finite_number(vehicle.shift_limit_minutes)
    shift_limit_seconds: int | None = None
    if not shift_limit_is_valid:
        errors.append("Shift limit must be finite.")
    elif vehicle.shift_limit_minutes <= 0:
        errors.append("Shift limit must be greater than zero.")
        shift_limit_is_valid = False
    else:
        shift_limit_seconds = shift_limit_minutes_to_seconds(
            vehicle.shift_limit_minutes
        )

    stops = list(plan.stops)
    if len(stops) < 2:
        errors.append("A route must contain at least a start and an end stop.")
        return ValidationResult(False, tuple(errors), 0.0, 0.0, 0, 0, 0.0, ())

    if stops[0].kind != "start":
        errors.append("The first stop must be the shift start.")
    if stops[-1].kind != "end":
        errors.append("The last stop must be the shift end.")
    if sum(stop.kind == "start" for stop in stops) != 1:
        errors.append("A route must contain exactly one start stop.")
    if sum(stop.kind == "end" for stop in stops) != 1:
        errors.append("A route must contain exactly one end stop.")

    if stops[0].node_id != vehicle.start_depot_id:
        errors.append("The route does not begin at the configured start depot.")
    if stops[-1].node_id != vehicle.end_depot_id:
        errors.append("The route does not end at the configured end depot.")

    allowed_kinds = {"start", "pickup", "unload", "end"}
    for index, stop in enumerate(stops):
        if stop.kind not in allowed_kinds:
            errors.append(f"Stop {index} has unsupported kind '{stop.kind}'.")
        if not _is_finite_number(stop.service_minutes):
            errors.append(f"Stop {index} service duration must be finite.")
        elif stop.service_minutes < 0:
            errors.append(f"Stop {index} has a negative service duration.")
        if stop.kind in {"start", "end"} and index not in {0, len(stops) - 1}:
            errors.append(f"Stop {index}: start/end stops may only appear at route boundaries.")

    pickup_volumes: dict[int, Decimal] = {}
    volume_values = [capacity_liters] if capacity_liters is not None else []
    for stop_index, stop in enumerate(stops):
        if stop.kind == "pickup" and _is_finite_volume(stop.pickup_liters):
            pickup_volume = _volume_decimal(stop.pickup_liters)
            pickup_volumes[stop_index] = pickup_volume
            volume_values.append(pickup_volume)

    volume_precision = _volume_precision(volume_values, len(pickup_volumes))

    elapsed_seconds = 0
    distance = 0.0
    load = Decimal("0")
    max_load = Decimal("0")
    reload_count = 0
    served: list[str] = []
    seen_containers: set[str] = set()

    for index, stop in enumerate(stops):
        if stop.kind == "pickup":
            if not stop.container_id:
                errors.append(f"Stop {index}: pickup is missing container_id.")
            elif stop.container_id in seen_containers:
                errors.append(f"Container '{stop.container_id}' is collected more than once.")
            else:
                seen_containers.add(stop.container_id)
                served.append(stop.container_id)

            if not _is_finite_volume(stop.pickup_liters):
                errors.append(f"Stop {index}: pickup volume must be finite.")
            elif stop.pickup_liters <= 0:
                errors.append(f"Stop {index}: pickup volume must be greater than zero.")
            else:
                next_load = _add_volumes_exactly(
                    load,
                    pickup_volumes[index],
                    precision=volume_precision,
                )
                try:
                    next_load_float = float(next_load)
                except (OverflowError, ValueError):
                    next_load_float = float("inf")

                if not isfinite(next_load_float):
                    errors.append(f"Collected load is not finite at stop {index}.")
                else:
                    load = next_load
                    max_load = max(max_load, load)
                    if capacity_liters is not None and load > capacity_liters:
                        errors.append(
                            f"Capacity exceeded at stop {index}: "
                            f"{load:g} L > {capacity_liters:g} L."
                        )

        elif stop.kind == "unload":
            if stop.node_id != vehicle.reload_depot_id:
                errors.append(f"Stop {index}: unloading is not at the configured reload depot.")
            if load <= 0:
                errors.append(f"Stop {index}: cannot unload an empty vehicle.")

            future_pickups = any(next_stop.kind == "pickup" for next_stop in stops[index + 1 :])
            if stop.continue_after_unload and not future_pickups:
                errors.append(
                    f"Stop {index}: marked as a reload, but no later collection trip exists."
                )
            if not stop.continue_after_unload and future_pickups:
                errors.append(
                    f"Stop {index}: marked as final unloading, but later pickups still exist."
                )

            if stop.continue_after_unload:
                reload_count += 1
            load = Decimal("0")

        if _is_finite_number(stop.service_minutes) and stop.service_minutes >= 0:
            elapsed_seconds += minutes_to_seconds_ceil(
                stop.service_minutes,
                field=f"service duration at stop {index}",
            )

        if index < len(stops) - 1:
            next_stop = stops[index + 1]
            leg = travel_costs.get((stop.node_id, next_stop.node_id))
            if leg is None:
                errors.append(
                    f"Missing travel cost from '{stop.node_id}' to '{next_stop.node_id}'."
                )
            else:
                if not _is_finite_number(leg.distance_km):
                    errors.append(
                        f"Travel distance from '{stop.node_id}' to "
                        f"'{next_stop.node_id}' must be finite."
                    )
                elif leg.distance_km < 0:
                    errors.append(
                        f"Travel distance from '{stop.node_id}' to "
                        f"'{next_stop.node_id}' cannot be negative."
                    )
                else:
                    next_distance = distance + leg.distance_km
                    if _is_finite_number(next_distance):
                        distance = next_distance
                    else:
                        errors.append(
                            f"Accumulated route distance is not finite after stop {index}."
                        )

                if not _is_finite_number(leg.duration_minutes):
                    errors.append(
                        f"Travel duration from '{stop.node_id}' to "
                        f"'{next_stop.node_id}' must be finite."
                    )
                elif leg.duration_minutes < 0:
                    errors.append(
                        f"Travel duration from '{stop.node_id}' to "
                        f"'{next_stop.node_id}' cannot be negative."
                    )
                else:
                    elapsed_seconds += minutes_to_seconds_ceil(
                        leg.duration_minutes,
                        field=(
                            f"travel duration {stop.node_id!r}->"
                            f"{next_stop.node_id!r}"
                        ),
                    )

    if load > 0:
        errors.append(f"Vehicle ends the shift carrying {load:g} L; final unloading is missing.")

    if max_reloads_is_valid and reload_count > vehicle.max_reloads:
        errors.append(
            f"Reload limit exceeded: {reload_count} > {vehicle.max_reloads}."
        )

    trip_count = len(served) and (reload_count + 1) or 0

    elapsed_minutes = seconds_to_minutes(elapsed_seconds)
    if not isfinite(elapsed_minutes):
        errors.append("Accumulated route duration is not finite.")
        elapsed_minutes = float_info.max

    if (
        shift_limit_is_valid
        and shift_limit_seconds is not None
        and elapsed_seconds > shift_limit_seconds
    ):
        errors.append(
            f"Shift limit exceeded: {elapsed_minutes:g} min > "
            f"{vehicle.shift_limit_minutes:g} min."
        )

    return ValidationResult(
        valid=not errors,
        errors=tuple(errors),
        distance_km=round(distance, 3),
        duration_minutes=elapsed_minutes,
        trip_count=trip_count,
        reload_count=reload_count,
        max_load_liters=round(float(max_load), 3),
        served_container_ids=tuple(served),
    )


def validate_collection_plan(
    plans: Sequence[RoutePlan],
    vehicles: Mapping[str, VehicleSpec],
    travel_costs: Mapping[tuple[str, str], TravelCost],
    expected_container_ids: set[str],
) -> tuple[bool, tuple[str, ...], dict[str, ValidationResult]]:
    """Validate all routes and ensure every expected container is assigned once."""
    errors: list[str] = []
    results: dict[str, ValidationResult] = {}
    assigned: list[str] = []
    used_vehicles: set[str] = set()

    for plan in plans:
        if plan.vehicle_id in used_vehicles:
            errors.append(f"Vehicle '{plan.vehicle_id}' has more than one route plan.")
            continue
        used_vehicles.add(plan.vehicle_id)

        vehicle = vehicles.get(plan.vehicle_id)
        if vehicle is None:
            errors.append(f"No vehicle specification found for '{plan.vehicle_id}'.")
            continue

        result = validate_route(plan, vehicle, travel_costs)
        results[plan.vehicle_id] = result
        errors.extend(f"{plan.vehicle_id}: {error}" for error in result.errors)
        assigned.extend(result.served_container_ids)

    duplicates = sorted({container_id for container_id in assigned if assigned.count(container_id) > 1})
    missing = sorted(expected_container_ids - set(assigned))
    unexpected = sorted(set(assigned) - expected_container_ids)

    if duplicates:
        errors.append(f"Containers assigned more than once: {', '.join(duplicates)}.")
    if missing:
        errors.append(f"Containers not assigned: {', '.join(missing)}.")
    if unexpected:
        errors.append(f"Unexpected containers assigned: {', '.join(unexpected)}.")

    return not errors, tuple(errors), results
