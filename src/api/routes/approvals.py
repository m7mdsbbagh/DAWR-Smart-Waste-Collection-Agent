from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from src.agent_tools import AGENT_SCENARIO_ID, AgentSession
from src.osrm_demo_scenarios import OSRM_DEMO_SCENARIO_ID
from src.plan_draft_store import (
    DraftConflictError,
    DraftNotFoundError,
    PlanDraftStore,
    StaleDraftError,
)
from src.api.dependencies import get_plan_draft_store, require_loopback, require_same_origin_browser_request


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/approvals", tags=["approvals"])


class PlanDraftDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: Literal["approved", "rejected"]
    expected_version: int = Field(ge=1)
    expected_snapshot_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    note: str | None = Field(default=None, max_length=500)


def _current_demo_fingerprint() -> str:
    """Keep the legacy fixture fingerprint contract for existing callers/tests."""
    session = AgentSession.synthetic_vehicle_failure_demo()
    return session.source_snapshot_fingerprint()


def _current_fingerprint_for_scenario(scenario_id: str) -> str:
    """Rebuild the exact supported synthetic source snapshot for a draft."""
    if scenario_id == AGENT_SCENARIO_ID:
        session = AgentSession.synthetic_vehicle_failure_demo()
    elif scenario_id == OSRM_DEMO_SCENARIO_ID:
        session = AgentSession.synthetic_osrm_integration_demo()
    else:
        raise DraftConflictError(
            "This draft references an unsupported scenario; it cannot be approved safely."
        )
    return session.source_snapshot_fingerprint()


@router.get("")
def list_pending_approvals(
    request: Request,
    store: PlanDraftStore = Depends(get_plan_draft_store),
) -> dict:
    require_loopback(request)
    try:
        items = store.list_drafts(status="pending_approval", limit=100)
    except Exception as exc:
        logger.warning("Approval queue unavailable (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "approval_store_unavailable", "message": "The local approval store is unavailable."},
        ) from None
    return {
        "items": items,
        "count": len(items),
        "data_origin": "synthetic",
        "execution_authorized": False,
    }


@router.get("/{draft_id}")
def read_approval_detail(
    draft_id: str,
    request: Request,
    store: PlanDraftStore = Depends(get_plan_draft_store),
) -> dict:
    require_loopback(request)
    try:
        draft = store.get_draft(draft_id, include_payload=True)
        events = store.list_events(draft_id)
    except DraftNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "draft_not_found", "message": "The requested plan draft was not found."},
        ) from None
    except Exception as exc:
        logger.warning("Approval detail unavailable (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "approval_store_unavailable", "message": "The local approval store is unavailable."},
        ) from None
    return {
        "draft": draft,
        "events": events,
        "execution_authorized": False,
        "dispatch_available": False,
    }


@router.post("/{draft_id}/decision")
def decide_plan_draft(
    draft_id: str,
    body: PlanDraftDecisionRequest,
    request: Request,
    store: PlanDraftStore = Depends(get_plan_draft_store),
) -> dict:
    require_same_origin_browser_request(request)

    try:
        # The draft's immutable scenario identity determines which source
        # fixture must be reconstructed for freshness verification. Never
        # compare an OSRM draft against the legacy offline fixture.
        existing_draft = store.get_draft(draft_id, include_payload=False)
        current_fingerprint = _current_fingerprint_for_scenario(
            existing_draft["scenario_id"]
        )
        draft = store.decide_draft(
            draft_id,
            body.decision,
            expected_version=body.expected_version,
            expected_snapshot_fingerprint=body.expected_snapshot_fingerprint,
            current_snapshot_fingerprint=current_fingerprint,
            actor="local_supervisor",
            note=body.note,
        )
    except DraftNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "draft_not_found", "message": "The requested plan draft was not found."},
        ) from None
    except StaleDraftError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "draft_stale", "message": str(exc)},
        ) from None
    except DraftConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "draft_conflict", "message": str(exc)},
        ) from None
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_decision", "message": str(exc)},
        ) from None
    except Exception as exc:
        logger.warning("Approval decision failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "approval_store_unavailable", "message": "The local approval store is unavailable."},
        ) from None

    return {
        "draft": draft,
        "execution_authorized": False,
        "dispatch_available": False,
        "message": (
            "Supervisor decision recorded for the local synthetic draft only. "
            "No plan activation or vehicle dispatch occurred."
        ),
    }
