"""Pure, deterministic collection eligibility and source-provenance policy.

This module deliberately has no database, SQLAlchemy, sensor-driver, or
routing dependencies so the business policy can be tested in isolation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from uuid import UUID


DEFAULT_MAX_READING_AGE = timedelta(hours=24)
SUPPORTED_READING_SOURCES = frozenset({"hardware", "simulated"})


class CollectionMode(StrEnum):
    """Explicit allowlist mode for readings entering a planning snapshot."""

    SIMULATION = "simulation"
    LIVE = "live"
    MIXED = "mixed"


_ALLOWED_SOURCES = MappingProxyType(
    {
        CollectionMode.SIMULATION: frozenset({"simulated"}),
        CollectionMode.LIVE: frozenset({"hardware"}),
        CollectionMode.MIXED: SUPPORTED_READING_SOURCES,
    }
)


def coerce_collection_mode(value: CollectionMode | str) -> CollectionMode:
    """Normalize a public mode value; invalid configuration fails closed."""

    if isinstance(value, CollectionMode):
        return value
    try:
        return CollectionMode(value)
    except (TypeError, ValueError) as exc:
        allowed = ", ".join(mode.value for mode in CollectionMode)
        raise ValueError(
            f"Unsupported collection mode {value!r}; expected one of: {allowed}"
        ) from exc


def allowed_sources_for_mode(
    mode: CollectionMode | str,
) -> frozenset[str]:
    return _ALLOWED_SOURCES[coerce_collection_mode(mode)]


class CollectionReason(StrEnum):
    COLLECTION_REQUIRED = "collection_required"
    BELOW_THRESHOLD = "below_threshold"
    CONTAINER_UNAVAILABLE = "container_unavailable"
    NODE_INACTIVE = "node_inactive"
    NO_READING = "no_reading"
    UNRELIABLE_READING = "unreliable_reading"
    STALE_READING = "stale_reading"
    FUTURE_READING = "future_reading"
    INVALID_SOURCE = "invalid_source"
    SOURCE_NOT_ALLOWED = "source_not_allowed"
    INVALID_DATA = "invalid_data"


@dataclass(frozen=True, slots=True)
class ContainerObservation:
    container_id: UUID
    code: str
    node_id: str
    capacity_liters: Decimal
    threshold_percent: Decimal
    status: str
    node_active: bool
    fill_percent: Decimal | None
    quality_status: str | None
    source: str | None
    measured_at: datetime | None


@dataclass(frozen=True, slots=True)
class CollectionDecision:
    observation: ContainerObservation
    reason: CollectionReason
    mode: CollectionMode = CollectionMode.SIMULATION
    estimated_liters: Decimal | None = None

    @property
    def eligible(self) -> bool:
        return self.reason == CollectionReason.COLLECTION_REQUIRED


def evaluate_collection(
    observation: ContainerObservation,
    *,
    now: datetime,
    mode: CollectionMode | str = CollectionMode.SIMULATION,
    max_reading_age: timedelta = DEFAULT_MAX_READING_AGE,
) -> CollectionDecision:
    """Evaluate collection demand and enforce the selected source allowlist.

    A source mismatch is reported only after the observation otherwise meets
    the collection threshold. This avoids reporting a provenance blocker for
    a reading that does not currently require collection.
    """

    selected_mode = coerce_collection_mode(mode)
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if max_reading_age <= timedelta(0):
        raise ValueError("max_reading_age must be positive")

    def decision(
        reason: CollectionReason,
        estimated_liters: Decimal | None = None,
    ) -> CollectionDecision:
        return CollectionDecision(
            observation=observation,
            reason=reason,
            mode=selected_mode,
            estimated_liters=estimated_liters,
        )

    if observation.status != "active":
        return decision(CollectionReason.CONTAINER_UNAVAILABLE)
    if not observation.node_active:
        return decision(CollectionReason.NODE_INACTIVE)
    if observation.measured_at is None:
        return decision(CollectionReason.NO_READING)

    source = observation.source
    if not isinstance(source, str) or source not in SUPPORTED_READING_SOURCES:
        return decision(CollectionReason.INVALID_SOURCE)
    if observation.quality_status != "valid":
        return decision(CollectionReason.UNRELIABLE_READING)

    capacity = observation.capacity_liters
    threshold = observation.threshold_percent
    fill = observation.fill_percent

    if (
        fill is None
        or not fill.is_finite()
        or not capacity.is_finite()
        or not threshold.is_finite()
        or capacity <= 0
        or not Decimal("0") <= fill <= Decimal("100")
        or not Decimal("0") <= threshold <= Decimal("100")
        or observation.measured_at.utcoffset() is None
    ):
        return decision(CollectionReason.INVALID_DATA)

    reading_age = now - observation.measured_at
    if reading_age < timedelta(0):
        return decision(CollectionReason.FUTURE_READING)
    if reading_age > max_reading_age:
        return decision(CollectionReason.STALE_READING)

    estimated_liters = capacity * fill / Decimal("100")
    if fill < threshold:
        return decision(
            CollectionReason.BELOW_THRESHOLD,
            estimated_liters,
        )

    if source not in allowed_sources_for_mode(selected_mode):
        return decision(
            CollectionReason.SOURCE_NOT_ALLOWED,
            estimated_liters,
        )

    return decision(
        CollectionReason.COLLECTION_REQUIRED,
        estimated_liters,
    )
