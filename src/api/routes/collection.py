from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy.exc import SQLAlchemyError

from src.api.dependencies import require_loopback
from src.api.schemas import (
    CollectionOverviewItem,
    CollectionOverviewResponse,
    CollectionOverviewSummary,
)
from src.collection_intelligence import get_collection_decisions
from src.collection_policy import CollectionMode


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/collection", tags=["collection"])


@router.get("/overview", response_model=CollectionOverviewResponse)
def read_collection_overview(
    request: Request,
    mode: CollectionMode = Query(default=CollectionMode.SIMULATION),
) -> CollectionOverviewResponse:
    """Return collection eligibility from the database using the selected policy.

    This is a read-only status query, not a transactional planning snapshot and
    not evidence that any physical collection action has occurred.
    """

    require_loopback(request)
    evaluated_at = datetime.now(timezone.utc)
    try:
        decisions = get_collection_decisions(mode=mode, now=evaluated_at)
    except (RuntimeError, ModuleNotFoundError) as exc:
        # Configuration/driver errors are deliberately sanitized; never return
        # database URLs, usernames, hostnames or local environment details.
        logger.warning(
            "Collection overview unavailable (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "collection_data_unavailable",
                "message": "Collection data is unavailable. Check the database configuration and required drivers.",
            },
        ) from None
    except SQLAlchemyError as exc:
        logger.warning(
            "Collection overview database query failed (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "collection_data_unavailable",
                "message": "The collection data service is temporarily unavailable.",
            },
        ) from None

    items = tuple(
        CollectionOverviewItem(
            container_code=decision.observation.code,
            capacity_liters=decision.observation.capacity_liters,
            fill_percent=decision.observation.fill_percent,
            estimated_liters=decision.estimated_liters,
            source=decision.observation.source,
            quality_status=decision.observation.quality_status,
            measured_at=decision.observation.measured_at,
            eligible=decision.eligible,
            reason=decision.reason,
        )
        for decision in decisions
    )
    eligible = tuple(item for item in items if item.eligible)
    estimated_collection_liters = sum(
        (item.estimated_liters or Decimal("0") for item in eligible),
        Decimal("0"),
    )

    return CollectionOverviewResponse(
        mode=mode,
        evaluated_at=evaluated_at,
        summary=CollectionOverviewSummary(
            total_containers=len(items),
            eligible_containers=len(eligible),
            excluded_containers=len(items) - len(eligible),
            estimated_collection_liters=estimated_collection_liters,
        ),
        items=items,
    )
