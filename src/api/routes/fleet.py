from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy.exc import SQLAlchemyError

from src.api.dependencies import require_loopback
from src.api.schemas import (
    FleetOverviewItem,
    FleetOverviewResponse,
    FleetOverviewSummary,
)
from src.fleet_intelligence import capture_fleet_snapshot


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/fleet", tags=["fleet"])


@router.get("/overview", response_model=FleetOverviewResponse)
def read_fleet_overview(request: Request) -> FleetOverviewResponse:
    """Return registered vehicle configuration and planning eligibility.

    This is a read-only fleet snapshot. It does not include GPS, drivers,
    fuel, maintenance history, vehicle dispatch or execution state.
    """
    require_loopback(request)
    try:
        snapshot = capture_fleet_snapshot()
    except (RuntimeError, ModuleNotFoundError, ValueError, SQLAlchemyError) as exc:
        logger.warning("Fleet overview unavailable (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "fleet_data_unavailable",
                "message": "Fleet configuration is unavailable. Check the database configuration and required drivers.",
            },
        ) from None
    return FleetOverviewResponse(
        captured_at=snapshot.captured_at,
        isolation_level=snapshot.isolation_level,
        read_only=snapshot.read_only,
        summary=FleetOverviewSummary(
            total_vehicles=snapshot.summary.total_vehicles,
            eligible_vehicles=snapshot.summary.eligible_vehicles,
            excluded_vehicles=snapshot.summary.excluded_vehicles,
            registered_capacity_liters=snapshot.summary.registered_capacity_liters,
            eligible_one_trip_capacity_liters=snapshot.summary.eligible_one_trip_capacity_liters,
            capacity_data_complete=snapshot.summary.capacity_data_complete,
        ),
        items=tuple(
            FleetOverviewItem(
                code=item.code,
                operational_status=item.operational_status,
                capacity_liters=item.capacity_liters,
                max_reloads=item.max_reloads,
                shift_limit_minutes=item.shift_limit_minutes,
                start_depot_node_id=item.start_depot_node_id,
                reload_depot_node_id=item.reload_depot_node_id,
                end_depot_node_id=item.end_depot_node_id,
                start_depot_active=item.start_depot_active,
                reload_depot_active=item.reload_depot_active,
                end_depot_active=item.end_depot_active,
                eligible_for_planning=item.eligible_for_planning,
                exclusion_reason=item.exclusion_reason,
            )
            for item in snapshot.vehicles
        ),
    )
