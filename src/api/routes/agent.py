from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.agent_runtime import AgentProtocolError, AgentRuntime
from src.agent_tools import AgentSession, AgentToolExecutor
from src.api.dependencies import get_agent_run_store, get_plan_draft_store, require_loopback
from src.agent_run_store import AgentRunConflictError, AgentRunNotFoundError, AgentRunStore
from src.phase2_agent_prompt import DAWR_PHASE2_AGENT_INSTRUCTIONS
from src.plan_draft_store import PlanDraftStore
from src.road_route_geometry import build_session_route_map
from src.weather_provider import fetch_open_meteo_forecast


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agent", tags=["agent"])
_RUN_GATE = threading.BoundedSemaphore(value=1)
_CLAIM_LOCK = threading.Lock()


class AgentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    goal: str = Field(min_length=1, max_length=4000)
    scenario_id: Literal[
        "synthetic_vehicle_failure_demo_v1",
        "synthetic_vehicle_failure_osrm_v1",
    ] = "synthetic_vehicle_failure_demo_v1"
    routing_mode: Literal["osrm_driving", "offline_estimated"] = "offline_estimated"


class _TimedModel:
    def __init__(self, delegate: Any) -> None:
        self.delegate = delegate
        self.round_trip_ms: list[float] = []

    @property
    def total_usage(self):
        return self.delegate.total_usage

    def respond(self, messages, tools):
        started = time.perf_counter()
        try:
            return self.delegate.respond(messages, tools)
        finally:
            self.round_trip_ms.append((time.perf_counter() - started) * 1000.0)


def _build_model():
    provider = os.getenv("DAWR_AGENT_PROVIDER", "gemini").strip().lower()
    if provider == "gemini":
        from src.gemini_interactions_model import (
            DEFAULT_MODEL,
            DEFAULT_THINKING_LEVEL,
            GeminiInteractionsModel,
        )

        return GeminiInteractionsModel(
            model=os.getenv("DAWR_GEMINI_MODEL", DEFAULT_MODEL),
            thinking_level=os.getenv("DAWR_GEMINI_THINKING_LEVEL", DEFAULT_THINKING_LEVEL),
            instructions=DAWR_PHASE2_AGENT_INSTRUCTIONS,
        )
    if provider == "openai":
        from src.openai_responses_model import (
            DEFAULT_MODEL,
            DEFAULT_REASONING_EFFORT,
            OpenAIResponsesModel,
        )

        return OpenAIResponsesModel(
            model=os.getenv("DAWR_OPENAI_MODEL", DEFAULT_MODEL),
            reasoning_effort=os.getenv("DAWR_OPENAI_REASONING_EFFORT", DEFAULT_REASONING_EFFORT),
            instructions=DAWR_PHASE2_AGENT_INSTRUCTIONS,
        )
    raise ValueError("DAWR_AGENT_PROVIDER must be 'gemini' or 'openai'")


def _usage_dict(model: Any) -> dict[str, int]:
    usage = model.total_usage
    return {
        "input_tokens": int(getattr(usage, "input_tokens", 0)),
        "output_tokens": int(getattr(usage, "output_tokens", 0)),
        "reasoning_tokens": int(
            getattr(usage, "reasoning_tokens", getattr(usage, "thinking_tokens", 0))
        ),
        "total_tokens": int(getattr(usage, "total_tokens", 0)),
    }


def _audit_dict(session: AgentSession) -> list[dict[str, Any]]:
    return [
        {
            "call_id": item.call_id,
            "tool_name": item.tool_name,
            "arguments": item.arguments,
            "status": item.status,
            "error_code": item.error_code,
            "started_at": item.started_at,
            "duration_ms": item.duration_ms,
        }
        for item in session.audit
    ]


def _request_fingerprint(body: AgentRunRequest) -> str:
    canonical = json.dumps(
        body.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _run_status_payload(record: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "idempotency_key": record["idempotency_key"],
        "run_id": record["run_id"],
        "status": record["status"],
        "created_at": record["created_at"],
        "updated_at": record["updated_at"],
    }
    if record["status"] == "completed":
        payload["result"] = record["response"]
    elif record["status"] in {"failed", "interrupted"}:
        payload["error_code"] = record["error_code"]
    return payload


@router.post("/run")
def run_agent(
    body: AgentRunRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    store: PlanDraftStore = Depends(get_plan_draft_store),
    run_store: AgentRunStore = Depends(get_agent_run_store),
) -> dict:
    require_loopback(request)
    if body.scenario_id == "synthetic_vehicle_failure_osrm_v1" and body.routing_mode != "osrm_driving":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "scenario_routing_mismatch",
                "message": "The OSRM integration fixture requires OSRM driving routing.",
            },
        )

    # Backward-compatible clients receive a generated key. Clients that need
    # retry safety must send the same Idempotency-Key for the same logical run.
    key = idempotency_key or str(uuid4())
    run_id = str(uuid4())
    try:
        with _CLAIM_LOCK:
            record, is_new = run_store.claim(
                key,
                _request_fingerprint(body),
                run_id=run_id,
            )
            gate_acquired = _RUN_GATE.acquire(blocking=False) if is_new else False
    except AgentRunConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "idempotency_key_conflict",
                "message": "This Idempotency-Key was already used for a different request.",
            },
        ) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_idempotency_key", "message": "Idempotency-Key must be a UUID."},
        ) from None

    if not is_new:
        record = run_store.get(key)
        if record["status"] == "completed":
            replay = dict(record["response"] or {})
            replay["idempotent_replay"] = True
            return replay
        if record["status"] == "running":
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED,
                headers={"Retry-After": "2"},
                content=_run_status_payload(record),
            )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": {
                    "code": "agent_run_interrupted" if record["status"] == "interrupted" else "agent_run_previously_failed",
                    "message": "This run did not complete. Review its status and any persisted draft before starting a new run with a new key.",
                    "run_id": record["run_id"],
                    "error_code": record["error_code"],
                }
            },
        )

    if not gate_acquired:
        run_store.release_unstarted(key)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "agent_busy", "message": "A DAWR Agent run is already in progress."},
        )

    started = time.perf_counter()
    session: AgentSession | None = None
    model: _TimedModel | None = None
    try:
        if body.scenario_id == "synthetic_vehicle_failure_osrm_v1":
            session = AgentSession.synthetic_osrm_integration_demo(
                routing_mode=body.routing_mode,
            )
        else:
            session = AgentSession.synthetic_vehicle_failure_demo(
                routing_mode=body.routing_mode,
            )
        executor = AgentToolExecutor(
            session, draft_store=store, weather_fetcher=fetch_open_meteo_forecast
        )
        try:
            model = _TimedModel(_build_model())
        except (ValueError, RuntimeError) as exc:
            logger.warning("Agent provider unavailable (%s)", type(exc).__name__)
            run_store.fail(key, "agent_provider_unavailable")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "agent_provider_unavailable", "message": "The configured LLM provider is unavailable. Check local provider configuration."},
            ) from None

        try:
            result = AgentRuntime(executor).run_turn(body.goal, model)
        except (AgentProtocolError, ValueError, RuntimeError) as exc:
            safe_provider_types = {
                "GeminiInteractionsError",
                "OpenAIResponsesError",
                "AgentProtocolError",
            }
            safe_reason = (
                str(exc)
                if type(exc).__name__ in safe_provider_types
                else "See exception type; message omitted."
            )
            audit_summary = [
                {
                    "tool": item.tool_name,
                    "status": item.status,
                    "error_code": item.error_code,
                    "duration_ms": item.duration_ms,
                }
                for item in session.audit
            ] if session is not None else []
            round_trip_ms = (
                [round(value, 1) for value in model.round_trip_ms]
                if model is not None else []
            )
            total_model_ms = round(sum(model.round_trip_ms), 1) if model is not None else 0.0
            total_tool_ms = round(
                sum(item.duration_ms for item in session.audit), 1
            ) if session is not None else 0.0
            logger.warning(
                "Agent run failed run_id=%s exception=%s reason=%s model_rounds=%s "
                "model_round_trip_ms=%s total_model_ms=%s total_tool_ms=%s tool_audit=%s",
                run_id,
                type(exc).__name__,
                safe_reason,
                len(round_trip_ms),
                round_trip_ms,
                total_model_ms,
                total_tool_ms,
                audit_summary,
            )
            run_store.fail(key, "agent_run_failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={"code": "agent_run_failed", "message": "The Agent run did not complete. Review the tool audit and provider configuration, then retry."},
            ) from None

        tool_results = [
            {
                "tool_name": item.tool_name,
                "ok": item.ok,
                "output": item.output,
                "error_code": item.error_code,
            }
            for item in result.tool_results
        ]
        drafts = [
            item.output
            for item in result.tool_results
            if item.ok and item.tool_name == "save_plan_draft"
        ]
        route_geometry_started_ns = time.perf_counter_ns()
        try:
            route_map = build_session_route_map(session)
        except Exception as exc:
            logger.warning(
                "Route geometry enrichment unavailable run_id=%s exception=%s",
                run_id,
                type(exc).__name__,
            )
            route_map = {
                "status": "unavailable",
                "provider": "OSRM Route API",
                "profile": "driving",
                "reason_code": "route_geometry_enrichment_error",
            }
        route_geometry_ms = round(
            (time.perf_counter_ns() - route_geometry_started_ns) / 1_000_000,
            3,
        )
        external_tools_used: list[dict[str, str]] = []
        local_integrations_used: list[dict[str, str]] = []
        if any(
            item.ok
            and item.tool_name in {"preview_collection_plan", "simulate_vehicle_failure"}
            and item.output.get("matrix_source") == "osrm_driving"
            for item in result.tool_results
        ):
            external_tools_used.append({
                "name": "OSRM Table API",
                "type": "external_api",
                "evidence": "A successful planning tool returned matrix_source=osrm_driving.",
            })
        if any(
            item.ok and item.tool_name == "get_operational_weather"
            and item.output.get("provider") == "Open-Meteo Forecast API"
            for item in result.tool_results
        ):
            external_tools_used.append({
                "name": "Open-Meteo Forecast API",
                "type": "external_api",
                "evidence": "A successful get_operational_weather tool returned validated forecast data.",
            })
        if drafts:
            local_integrations_used.append({
                "name": "Local SQLite plan-draft store",
                "type": "local_database",
                "evidence": "A durable draft ID was returned by save_plan_draft.",
            })
        response_payload = {
            "run_id": run_id,
            "idempotency_key": key,
            "idempotent_replay": False,
            "status": "completed",
            "goal": body.goal,
            "provider": os.getenv("DAWR_AGENT_PROVIDER", "gemini").strip().lower(),
            "model": model.delegate.model,
            "routing_mode": body.routing_mode,
            "scenario_id": session.scenario_id,
            "fixture_sha256": session.fixture_sha256,
            "simulation": True,
            "data_provenance": session.data_provenance,
            "final_text": result.final_text,
            "model_rounds": result.model_rounds,
            "tool_audit": _audit_dict(session),
            "tool_results": tool_results,
            "route_map": route_map,
            "drafts": drafts,
            "external_tools_used": external_tools_used,
            "external_tool_count": len(external_tools_used),
            "local_integrations_used": local_integrations_used,
            "usage": _usage_dict(model),
            "timing": {
                "model_round_trip_ms": [round(value, 1) for value in model.round_trip_ms],
                "total_model_ms": round(sum(model.round_trip_ms), 1),
                "total_tool_ms": round(sum(item.duration_ms for item in session.audit), 3),
                "route_geometry_ms": route_geometry_ms,
                "route_geometry_requests": int(route_map.get("request_count", 0)),
                "total_wall_ms": round((time.perf_counter() - started) * 1000.0, 3),
            },
            "execution_authorized": False,
            "dispatch_available": False,
        }
        response_payload = jsonable_encoder(response_payload)
        run_store.complete(key, response_payload)
        return response_payload
    except HTTPException as exc:
        # Preserve an already-recorded failure; unexpected HTTP failures are
        # also terminal for this key so a retry cannot repeat uncertain work.
        try:
            record = run_store.get(key)
            if record["status"] == "running":
                run_store.fail(key, "agent_http_error")
        except Exception:
            logger.exception("Could not finalize Agent run state run_id=%s", run_id)
        raise exc
    except Exception as exc:
        logger.warning(
            "Agent run aborted run_id=%s exception=%s",
            run_id,
            type(exc).__name__,
        )
        try:
            record = run_store.get(key)
            if record["status"] == "running":
                run_store.fail(key, "agent_internal_error")
        except Exception:
            logger.exception("Could not finalize Agent run state run_id=%s", run_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "agent_internal_error", "message": "The Agent run could not be completed."},
        ) from None
    finally:
        _RUN_GATE.release()


@router.get("/runs/{idempotency_key}")
def get_agent_run_status(
    idempotency_key: str,
    request: Request,
    run_store: AgentRunStore = Depends(get_agent_run_store),
) -> dict:
    require_loopback(request)
    try:
        record = run_store.get(idempotency_key)
    except AgentRunNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "agent_run_not_found", "message": "No Agent run exists for this key."},
        ) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_idempotency_key", "message": "Idempotency-Key must be a UUID."},
        ) from None
    return _run_status_payload(record)

