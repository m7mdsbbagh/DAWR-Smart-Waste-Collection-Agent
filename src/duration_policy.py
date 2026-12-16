"""Canonical duration conversion shared by DAWR's solver and validator.

Travel legs and stop service durations are rounded up independently to whole
seconds. This is conservative for feasibility and matches PyVRP's integer
matrix representation. Shift limits are rounded down to whole seconds so a
conversion can never extend the permitted shift.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, localcontext


SECONDS_PER_MINUTE = 60
PICKUP_SERVICE_MINUTES = 5
UNLOAD_SERVICE_MINUTES = 10
PICKUP_SERVICE_SECONDS = PICKUP_SERVICE_MINUTES * SECONDS_PER_MINUTE
UNLOAD_SERVICE_SECONDS = UNLOAD_SERVICE_MINUTES * SECONDS_PER_MINUTE


def _minutes_as_decimal(value: int | float | Decimal, *, field: str) -> Decimal:
    """Convert supported numeric minute values without binary-float arithmetic."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{field} must be a numeric minute value")

    try:
        minutes = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be a finite minute value") from exc

    if not minutes.is_finite():
        raise ValueError(f"{field} must be a finite minute value")

    if minutes < 0:
        raise ValueError(f"{field} cannot be negative")

    return minutes


def minutes_to_seconds_ceil(
    minutes: int | float | Decimal,
    *,
    field: str = "duration",
) -> int:
    """Round one non-negative duration component up to an integer second."""
    value = _minutes_as_decimal(minutes, field=field)
    with localcontext() as context:
        context.prec = max(context.prec, len(value.as_tuple().digits) + 4)
        seconds = value * SECONDS_PER_MINUTE
        return int(seconds.to_integral_value(rounding=ROUND_CEILING))


def shift_limit_minutes_to_seconds(
    minutes: int | float | Decimal,
    *,
    field: str = "shift limit",
) -> int:
    """Convert a positive shift limit down to whole seconds conservatively."""
    value = _minutes_as_decimal(minutes, field=field)
    if value <= 0:
        raise ValueError(f"{field} must be greater than zero")

    with localcontext() as context:
        context.prec = max(context.prec, len(value.as_tuple().digits) + 4)
        seconds = value * SECONDS_PER_MINUTE
        return int(seconds.to_integral_value(rounding=ROUND_FLOOR))


def seconds_to_minutes(seconds: int) -> float:
    """Convert a non-negative integer-second duration for reporting/API output."""
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 0:
        raise ValueError("seconds must be a non-negative integer")
    try:
        return seconds / SECONDS_PER_MINUTE
    except OverflowError:
        return float("inf")



def seconds_delta_to_minutes(seconds_delta: int) -> float:
    """Convert a signed integer-second difference to minutes.

    Unlike a route duration, a solver delta may be negative when the
    comparison solver is faster. Keep this conversion separate from
    ``seconds_to_minutes``, which intentionally rejects negative durations.
    """
    if isinstance(seconds_delta, bool) or not isinstance(seconds_delta, int):
        raise ValueError("seconds_delta must be a signed integer")
    try:
        return seconds_delta / SECONDS_PER_MINUTE
    except OverflowError as exc:
        raise ValueError("seconds_delta is too large to represent in minutes") from exc
