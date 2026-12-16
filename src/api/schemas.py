from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from src.collection_policy import CollectionMode, CollectionReason


class CollectionOverviewItem(BaseModel):
    """A single database-backed collection eligibility decision."""

    model_config = ConfigDict(frozen=True)

    container_code: str
    capacity_liters: Decimal
    fill_percent: Decimal | None
    estimated_liters: Decimal | None
    source: str | None
    quality_status: str | None
    measured_at: datetime | None
    eligible: bool
    reason: CollectionReason


class CollectionOverviewSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_containers: int
    eligible_containers: int
    excluded_containers: int
    estimated_collection_liters: Decimal


class CollectionOverviewResponse(BaseModel):
    """Read-only collection status evaluated under an explicit source policy."""

    model_config = ConfigDict(frozen=True)

    data_origin: Literal["database"] = "database"
    mode: CollectionMode
    evaluated_at: datetime
    summary: CollectionOverviewSummary
    items: tuple[CollectionOverviewItem, ...]


class FleetOverviewItem(BaseModel):
    """A database-backed vehicle configuration and planning-readiness result."""

    model_config = ConfigDict(frozen=True)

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


class FleetOverviewSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_vehicles: int
    eligible_vehicles: int
    excluded_vehicles: int
    registered_capacity_liters: Decimal | None
    eligible_one_trip_capacity_liters: Decimal
    capacity_data_complete: bool


class FleetOverviewResponse(BaseModel):
    """Fleet configuration captured from a read-only database snapshot."""

    model_config = ConfigDict(frozen=True)

    data_origin: Literal["database"] = "database"
    captured_at: datetime
    isolation_level: Literal["repeatable read"] = "repeatable read"
    read_only: Literal[True] = True
    summary: FleetOverviewSummary
    items: tuple[FleetOverviewItem, ...]
