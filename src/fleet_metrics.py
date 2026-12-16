"""Shared, validated fleet-duration reporting metrics."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Iterable


@dataclass(frozen=True, slots=True)
class FleetDurationMetrics:
    """Aggregate route durations without conflating work and elapsed time."""

    total_vehicle_minutes: float
    fleet_makespan_minutes: float
    route_count: int


def summarize_fleet_durations(
    route_durations_minutes: Iterable[int | float | Decimal],
) -> FleetDurationMetrics:
    """Return sum of route work and longest route duration.

    ``total_vehicle_minutes`` is cumulative vehicle work. ``fleet_makespan`` is
    the longest route duration and represents elapsed fleet time only when all
    routes share a concurrent start time. The helper does not assume start
    schedules or inter-route dependencies.
    """
    values: list[Decimal] = []
    try:
        iterator = iter(route_durations_minutes)
    except TypeError as exc:
        raise ValueError("route durations must be an iterable of numbers") from exc

    for value in iterator:
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            raise ValueError("route durations must be numeric and non-boolean")
        try:
            duration = value if isinstance(value, Decimal) else Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("route durations must be finite numbers") from exc
        if not duration.is_finite() or duration < 0:
            raise ValueError("route durations must be finite and non-negative")
        values.append(duration)

    total = sum(values, Decimal("0"))
    makespan = max(values, default=Decimal("0"))
    total_float = float(total)
    makespan_float = float(makespan)
    if total_float == float("inf") or makespan_float == float("inf"):
        raise ValueError("fleet duration aggregate is too large to report")

    return FleetDurationMetrics(
        total_vehicle_minutes=total_float,
        fleet_makespan_minutes=makespan_float,
        route_count=len(values),
    )
