"""Allowlisted tools for synthetic and LIVE DAWR Agent sessions.

By default the executor exposes only the original four read-only tools. A
weather provider may be explicitly injected for synthetic sessions to enable
one external context lookup. A PlanDraftStore may be explicitly supplied to
enable one additional, narrowly scoped action: persisting an independently
validated synthetic plan draft for human review. No tool can approve, activate,
dispatch, or mutate live records. Provider-specific model integration remains
outside this module.
"""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite
from decimal import Decimal
from time import perf_counter
from typing import Any, Callable, Mapping
from uuid import uuid4

from src.fleet_metrics import summarize_fleet_durations
from src.plan_draft_store import (
    DraftConflictError,
    PlanDraftStore,
    planning_snapshot_fingerprint,
)


MAX_TOOL_CALLS_PER_SESSION = 12
MAX_ARGUMENTS_BYTES = 8_192
LIVE_AGENT_SOLVER_RUNTIME_SECONDS = 10.0
AGENT_SCENARIO_ID = "synthetic_vehicle_failure_demo_v1"


def _classify_live_data_provenance(
    source_counts: Mapping[str, int],
) -> str:
    """Classify every observation source in a LIVE planning snapshot.

    Source labels are intentionally matched exactly, as in collection_policy.
    A database ``hardware`` label is not independent proof of device identity.
    """
    sources = {
        source
        for source, count in source_counts.items()
        if isinstance(source, str)
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count > 0
    }

    if sources == {"hardware"}:
        return "database_hardware_labeled"
    if sources == {"simulated"}:
        return "database_simulated"
    if sources == {"hardware", "simulated"}:
        return "database_mixed_sources"
    if not sources:
        return "database_no_source_evidence"
    return "database_unverified_sources"


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


@dataclass(frozen=True, slots=True)
class ToolCallAudit:
    call_id: str
    tool_name: str
    arguments: dict[str, Any]
    status: str
    error_code: str | None
    started_at: str
    duration_ms: float


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    call_id: str
    tool_name: str
    ok: bool
    output: dict[str, Any]
    error_code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool_name": self.tool_name,
            "ok": self.ok,
            "output": self.output,
            "error_code": self.error_code,
        }


@dataclass(frozen=True, slots=True)
class PlanArtifact:
    plan_id: str
    kind: str
    planning: Any
    outcome: Any
    created_at: str
    source_snapshot_fingerprint: str
    routing_mode: str | None = None
    data_provenance: str = "synthetic"
    collection_mode: str = "simulation"
    simulation: bool = True
    execution_authorized: bool = False
    snapshot_captured_at: str | None = None
    # Retain the exact matrix/coordinates used by the validated candidate for
    # post-run route visualization. These are in-memory only and never enter
    # LLM tool output or the persisted plan draft.
    routing_matrix: Any | None = None
    routing_coordinates: tuple[Any, ...] = ()


@dataclass(slots=True)
class AgentSession:
    """In-memory context for one bounded, read-only Agent session."""

    planning: Any
    failed_vehicle_code: str | None
    matrix_builder: Callable[[Any], tuple[Any, tuple[Any, ...]]]
    plan_runner: Callable[[Any, Callable], Any]
    failure_transform: Callable[[Any, str], Any]
    scenario_id: str = AGENT_SCENARIO_ID
    session_id: str = field(default_factory=lambda: uuid4().hex)
    data_provenance: str = "synthetic"
    collection_mode: str = "simulation"
    simulation: bool = True
    scenario_name: str = "Synthetic multi-vehicle recovery demo"
    snapshot_captured_at: datetime | None = None
    routing_mode: str | None = None
    source_counts: dict[str, int] = field(default_factory=dict)
    max_snapshot_age_seconds: float = 120.0
    coordinate_builder: Callable[[Any], tuple[Any, ...]] | None = None
    weather_coordinate_builder: Callable[[], tuple[Any, ...]] | None = None
    fixture_sha256: str | None = None
    routing_base_url: str | None = None
    plans: dict[str, PlanArtifact] = field(default_factory=dict)
    comparisons: dict[str, dict[str, Any]] = field(default_factory=dict)
    audit: list[ToolCallAudit] = field(default_factory=list)
    _plan_counter: int = 0

    @classmethod
    def synthetic_vehicle_failure_demo(
        cls,
        *,
        routing_mode: str = "offline_estimated",
        osrm_base_url: str | None = None,
    ) -> "AgentSession":
        """Create the synthetic fixture, optionally using the real OSRM API.

        The default remains the existing deterministic synthetic matrix so all
        historical tests and offline demos preserve their behavior. Selecting
        ``osrm_driving`` makes a real HTTP request for the synthetic coordinates;
        failures are surfaced and never replaced silently with estimates.
        """
        from src.demo_scenarios import (
            build_vehicle_failure_demo_matrix,
            build_vehicle_failure_demo_scenario,
            create_vehicle_unavailable_snapshot,
        )
        from src.routing_provider import build_routing_matrix, resolve_routing_mode

        selected_routing_mode = resolve_routing_mode(routing_mode)
        scenario = build_vehicle_failure_demo_scenario()

        def matrix_builder(planning: Any) -> tuple[Any, tuple[Any, ...]]:
            synthetic_matrix, coordinates = build_vehicle_failure_demo_matrix(planning)
            if selected_routing_mode == "offline_estimated":
                return synthetic_matrix, coordinates
            matrix = build_routing_matrix(
                coordinates,
                mode=selected_routing_mode,
                osrm_base_url=osrm_base_url,
            )
            return matrix, coordinates

        return cls(
            planning=scenario.planning,
            failed_vehicle_code=scenario.failed_vehicle_code,
            matrix_builder=matrix_builder,
            plan_runner=_run_planning,
            failure_transform=create_vehicle_unavailable_snapshot,
            scenario_name=(
                "Synthetic 18-job / 3-vehicle recovery demo "
                f"({selected_routing_mode})"
            ),
            routing_mode=selected_routing_mode,
            source_counts={"simulated": len(scenario.planning.jobs)},
        )

    @classmethod
    def synthetic_osrm_integration_demo(
        cls,
        *,
        routing_mode: str = "osrm_driving",
        osrm_base_url: str | None = None,
    ) -> "AgentSession":
        """Create the road-aligned synthetic fixture for the competition workflow.

        This fixture is intentionally separate from the historical offline demo.
        It only accepts OSRM driving so a caller cannot silently label estimated
        costs as real road-network routing.
        """
        from src.osrm_demo_scenarios import (
            OSRM_DEMO_FIXTURE_PATH,
            build_osrm_integration_coordinates,
            build_osrm_integration_scenario,
            build_osrm_integration_weather_coordinates,
            create_osrm_integration_recovery_snapshot,
        )
        from src.routing_provider import (
            OSRM_BASE_URL_ENV,
            build_routing_matrix,
            resolve_routing_mode,
        )
        from src.road_matrix import DEFAULT_OSRM_URL

        selected_routing_mode = resolve_routing_mode(routing_mode)
        if selected_routing_mode != "osrm_driving":
            raise ValueError("The OSRM integration fixture requires osrm_driving routing")

        scenario = build_osrm_integration_scenario()
        resolved_osrm_base_url = (
            osrm_base_url
            or os.getenv(OSRM_BASE_URL_ENV)
            or DEFAULT_OSRM_URL
        )

        def coordinate_builder(planning: Any) -> tuple[Any, ...]:
            return build_osrm_integration_coordinates(planning)

        def matrix_builder(planning: Any) -> tuple[Any, tuple[Any, ...]]:
            coordinates = coordinate_builder(planning)
            matrix = build_routing_matrix(
                coordinates,
                mode="osrm_driving",
                osrm_base_url=resolved_osrm_base_url,
            )
            return matrix, coordinates

        fixture_hash = hashlib.sha256(OSRM_DEMO_FIXTURE_PATH.read_bytes()).hexdigest()
        return cls(
            planning=scenario.planning,
            failed_vehicle_code=scenario.failed_vehicle_code,
            matrix_builder=matrix_builder,
            plan_runner=_run_planning,
            failure_transform=create_osrm_integration_recovery_snapshot,
            scenario_id=scenario.scenario_id,
            data_provenance="synthetic",
            collection_mode="simulation",
            simulation=True,
            scenario_name="OSRM-routed synthetic Irbid recovery demonstration",
            routing_mode=selected_routing_mode,
            source_counts={"simulated": len(scenario.planning.jobs)},
            coordinate_builder=coordinate_builder,
            weather_coordinate_builder=build_osrm_integration_weather_coordinates,
            fixture_sha256=fixture_hash,
            routing_base_url=resolved_osrm_base_url,
        )

    @classmethod
    def from_live_database(
        cls,
        *,
        routing_mode: str,
        max_snapshot_age_seconds: float = 120.0,
    ) -> "AgentSession":
        """Capture a live-mode database snapshot using a read-only transaction."""
        from src.collection_policy import CollectionMode
        from src.planning_service import capture_planning_snapshot

        snapshot = capture_planning_snapshot(
            collection_mode=CollectionMode.LIVE,
        )
        return cls.from_live_snapshot(
            snapshot,
            routing_mode=routing_mode,
            max_snapshot_age_seconds=max_snapshot_age_seconds,
        )

    @classmethod
    def from_live_snapshot(
        cls,
        snapshot: Any,
        *,
        routing_mode: str,
        max_snapshot_age_seconds: float = 120.0,
    ) -> "AgentSession":
        """Build read-only Agent tools around one validated LIVE snapshot.

        The snapshot is immutable session input. The database transaction has
        already closed; planning and optional routing operate only on its data.
        """
        from src.collection_policy import CollectionMode
        from src.demo_scenarios import create_vehicle_unavailable_snapshot
        from src.road_matrix import RoadRoutingError
        from src.routing_provider import (
            build_routing_matrix,
            resolve_live_osrm_base_url,
            resolve_routing_mode,
        )
        from src.travel_matrix import required_node_ids

        if routing_mode is None or not isinstance(routing_mode, str) or not routing_mode.strip():
            raise ValueError("A routing mode must be selected explicitly for a live Agent session")
        selected_routing_mode = resolve_routing_mode(routing_mode)

        if snapshot.read_only is not True:
            raise ValueError("Live Agent sessions require a READ ONLY planning snapshot")
        if str(snapshot.isolation_level).strip().lower() != "repeatable read":
            raise ValueError("Live Agent sessions require REPEATABLE READ isolation")
        captured_at = snapshot.captured_at
        if not isinstance(captured_at, datetime) or captured_at.utcoffset() is None:
            raise ValueError("Live Agent snapshot timestamp must be timezone-aware")
        if snapshot.planning.collection_mode != CollectionMode.LIVE:
            raise ValueError("Live Agent sessions require CollectionMode.LIVE data")
        if isinstance(max_snapshot_age_seconds, bool) or not isinstance(
            max_snapshot_age_seconds, (int, float)
        ):
            raise ValueError("max_snapshot_age_seconds must be finite and positive")
        try:
            snapshot_age_limit = float(max_snapshot_age_seconds)
        except (OverflowError, ValueError) as exc:
            raise ValueError(
                "max_snapshot_age_seconds must be finite and positive"
            ) from exc
        if not isfinite(snapshot_age_limit) or snapshot_age_limit <= 0:
            raise ValueError("max_snapshot_age_seconds must be finite and positive")

        coordinate_map = {item.node_id: item for item in snapshot.coordinates}
        if len(coordinate_map) != len(snapshot.coordinates):
            raise ValueError("Planning snapshot contains duplicate routing node IDs")

        def coordinates_for(planning: Any) -> tuple[Any, ...]:
            required = required_node_ids(planning)
            missing = set(required) - set(coordinate_map)
            if missing:
                raise ValueError(
                    f"Planning snapshot is missing routing coordinates: {sorted(missing)}"
                )
            return tuple(coordinate_map[node_id] for node_id in required)

        def matrix_builder(planning: Any) -> tuple[Any, tuple[Any, ...]]:
            coordinates = coordinates_for(planning)
            live_osrm_base_url = (
                resolve_live_osrm_base_url()
                if selected_routing_mode == "osrm_driving"
                else None
            )
            matrix = build_routing_matrix(
                coordinates,
                mode=selected_routing_mode,
                osrm_base_url=live_osrm_base_url,
            )
            return matrix, coordinates

        def plan_runner(planning: Any, matrix_provider: Callable) -> Any:
            # Import orchestration lazily so status-only tools do not load the
            # solver adapter or require PyVRP merely to inspect a snapshot.
            from src.planning_service import PlanningOutcome, generate_plan

            try:
                return generate_plan(
                    planning,
                    matrix_provider=matrix_provider,
                    solver_runtime_seconds=LIVE_AGENT_SOLVER_RUNTIME_SECONDS,
                )
            except RoadRoutingError as exc:
                return PlanningOutcome(
                    status="routing_failed",
                    reasons=(str(exc),),
                )

        source_counts: dict[str, int] = {}
        for decision in snapshot.planning.decisions:
            raw_source = decision.observation.source
            source = raw_source if isinstance(raw_source, str) and raw_source else "unknown"
            source_counts[source] = source_counts.get(source, 0) + 1
        data_provenance = _classify_live_data_provenance(source_counts)
        job_sources = {
            getattr(job, "source", None)
            for job in snapshot.planning.jobs
        }
        simulation = (
            job_sources != {"hardware"}
            if job_sources
            else data_provenance != "database_hardware_labeled"
        )

        session = cls(
            planning=snapshot.planning,
            failed_vehicle_code=None,
            matrix_builder=matrix_builder,
            plan_runner=plan_runner,
            failure_transform=create_vehicle_unavailable_snapshot,
            scenario_id=f"live-db-{uuid4().hex[:12]}",
            data_provenance=data_provenance,
            collection_mode=CollectionMode.LIVE.value,
            simulation=simulation,
            scenario_name="Live database planning snapshot",
            snapshot_captured_at=captured_at,
            routing_mode=selected_routing_mode,
            source_counts=source_counts,
            max_snapshot_age_seconds=snapshot_age_limit,
        )
        session.ensure_snapshot_fresh()
        return session

    def ensure_snapshot_fresh(self) -> float | None:
        """Reject stale or future-dated live snapshots before tool use."""
        if self.snapshot_captured_at is None:
            return None
        captured_at = self.snapshot_captured_at
        if captured_at.utcoffset() is None:
            raise ValueError("Snapshot timestamp must be timezone-aware")
        age_seconds = (datetime.now(timezone.utc) - captured_at.astimezone(timezone.utc)).total_seconds()
        if age_seconds < 0:
            raise ValueError("Planning snapshot timestamp is in the future")
        if age_seconds > self.max_snapshot_age_seconds:
            raise ValueError(
                "Planning snapshot is stale; capture a new snapshot before using live Agent tools"
            )
        return round(age_seconds, 3)

    def source_snapshot_fingerprint(self) -> str:
        """Identify the immutable source planning state for this Agent session."""
        base_fingerprint = planning_snapshot_fingerprint(
            self.planning,
            scenario_id=self.scenario_id,
            data_provenance=self.data_provenance,
            collection_mode=str(self.collection_mode),
        )
        if self.fixture_sha256 is None:
            return base_fingerprint
        return hashlib.sha256(
            f"{base_fingerprint}:{self.fixture_sha256}".encode("ascii")
        ).hexdigest()

    def next_plan_id(self, kind: str) -> str:
        self._plan_counter += 1
        return f"{kind}-{self.session_id[:12]}-{self._plan_counter:03d}"


def _run_planning(planning: Any, matrix_builder: Callable) -> Any:
    """Use DAWR's existing planning service and independent validator."""
    from src.planning_service import generate_plan

    return generate_plan(
        planning,
        matrix_provider=matrix_builder,
        solver_runtime_seconds=10.0,
    )


def _decimal_text(value: Decimal) -> str:
    return format(value, "f")


def _plan_metrics(artifact: PlanArtifact) -> dict[str, Any]:
    outcome = artifact.outcome
    candidate = outcome.candidate
    validation = outcome.validation

    if not outcome.valid or candidate is None or validation is None:
        raise ValueError("Only independently validated plans can be compared")

    route_results = validation.routes
    duration_metrics = summarize_fleet_durations(
        result.duration_minutes for result in route_results.values()
    )
    distances = [result.distance_km for result in route_results.values()]

    assignments: dict[str, str] = {}
    routes: list[dict[str, Any]] = []

    for route in candidate.routes:
        for container_id in route.served_container_ids:
            if container_id in assignments:
                raise ValueError("Validated plan contains duplicate container assignment")
            assignments[container_id] = route.vehicle_code

        verified = route_results[route.vehicle_id]
        routes.append({
            "vehicle_code": route.vehicle_code,
            "trip_count": verified.trip_count,
            "reload_count": verified.reload_count,
            "duration_minutes": round(verified.duration_minutes, 3),
            "distance_km": round(verified.distance_km, 3),
            "peak_load_liters": round(verified.max_load_liters, 3),
            "served_container_ids": list(route.served_container_ids),
            "node_sequence": list(route.node_sequence),
            "trip_loads_liters": [format(load, "f") for load in route.trip_loads_liters],
        })

    return {
        "route_count": len(candidate.routes),
        "served_job_count": len(assignments),
        "total_vehicle_minutes": duration_metrics.total_vehicle_minutes,
        "fleet_makespan_minutes": duration_metrics.fleet_makespan_minutes,
        "total_distance_km": sum(distances),
        "assignments": assignments,
        "routes": routes,
    }


def _serialize_plan(artifact: PlanArtifact) -> dict[str, Any]:
    outcome = artifact.outcome
    candidate = outcome.candidate
    validation = outcome.validation

    if not outcome.valid or candidate is None or validation is None:
        return {
            "plan_id": artifact.plan_id,
            "plan_kind": artifact.kind,
            "status": outcome.status,
            "valid": False,
            "solver": outcome.solver,
            "data_provenance": artifact.data_provenance,
            "collection_mode": artifact.collection_mode,
            "simulation": artifact.simulation,
            "execution_authorized": artifact.execution_authorized,
            "snapshot_captured_at": artifact.snapshot_captured_at,
            "reasons": list(outcome.reasons),
        }

    metrics = _plan_metrics(artifact)
    return {
        "plan_id": artifact.plan_id,
        "plan_kind": artifact.kind,
        "created_at": artifact.created_at,
        "status": outcome.status,
        "valid": True,
        "optimality_proven": bool(outcome.optimality_proven),
        "solver": outcome.solver,
        "matrix_source": candidate.matrix_source,
        "routing_mode": artifact.routing_mode,
        "source_snapshot_fingerprint": artifact.source_snapshot_fingerprint,
        "data_provenance": artifact.data_provenance,
        "collection_mode": artifact.collection_mode,
        "simulation": artifact.simulation,
        "execution_authorized": artifact.execution_authorized,
        "snapshot_captured_at": artifact.snapshot_captured_at,
        "served_job_count": metrics["served_job_count"],
        "route_count": metrics["route_count"],
        "total_vehicle_minutes": round(metrics["total_vehicle_minutes"], 3),
        "fleet_makespan_minutes": round(metrics["fleet_makespan_minutes"], 3),
        "total_distance_km": round(metrics["total_distance_km"], 3),
        "routes": metrics["routes"],
        "validation": {
            "valid": validation.valid,
            "errors": list(validation.errors),
        },
    }


def _tool_definitions(
    vehicle_codes: tuple[str, ...],
    *,
    collection_mode: str = "simulation",
    data_provenance: str = "synthetic",
    routing_mode: str | None = None,
) -> tuple[ToolDefinition, ...]:
    empty_object = {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    }
    live_session = collection_mode == "live"
    status_description = (
        f"Read a read-only PostgreSQL planning snapshot in LIVE collection mode "
        f"with provenance {data_provenance!r}. Only hardware-labeled readings "
        "are eligible; the source label is not independent device attestation. "
        "No operational action is authorized."
        if live_session
        else "Read the current in-memory DAWR synthetic scenario: eligible collection "
             "jobs, demand, available vehicles, and data provenance. This tool "
             "does not read live sensor data."
    )
    if live_session:
        preview_description = (
            "Run DAWR planning and independent validation against the captured LIVE "
            "read-only snapshot using the explicitly selected routing mode. The result "
            "is an in-memory preview only; it is not persisted, approved, or activated."
        )
    elif routing_mode == "osrm_driving":
        preview_description = (
            "Run the DAWR planning service and independent validator for the synthetic "
            "scenario. This session is configured for osrm_driving and makes a real "
            "external HTTP request to the OSRM Table API for the travel matrix. If the "
            "service fails, report failure; do not substitute estimates. The plan is "
            "kept in memory until save_plan_draft is explicitly called."
        )
    else:
        preview_description = (
            "Run the DAWR planning service and independent validator for the synthetic "
            "scenario using the configured routing mode. offline_estimated is a local "
            "estimate, not an external road API. The plan is kept in memory until "
            "save_plan_draft is explicitly called."
        )
    return (
        ToolDefinition(
            name="get_collection_status",
            description=status_description,
            parameters=empty_object,
        ),
        ToolDefinition(
            name="preview_collection_plan",
            description=preview_description,
            parameters=empty_object,
        ),
        ToolDefinition(
            name="simulate_vehicle_failure",
            description=(
                "Create an in-memory scenario excluding one available vehicle, "
                "then re-run DAWR planning and independent validation using this "
                f"session's routing mode ({routing_mode or 'unspecified'}). Requires "
                "a previously validated baseline plan. Never changes live state."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "vehicle_code": {
                        "type": "string",
                        "enum": list(vehicle_codes),
                    }
                },
                "required": ["vehicle_code"],
                "additionalProperties": False,
            },
        ),
        ToolDefinition(
            name="compare_plan_scenarios",
            description=(
                "Compare two independently validated DAWR plans using their "
                "solver and validator outputs. Returns reassigned jobs and "
                "before/after operating metrics."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "baseline_plan_id": {"type": "string"},
                    "recovery_plan_id": {"type": "string"},
                },
                "required": ["baseline_plan_id", "recovery_plan_id"],
                "additionalProperties": False,
            },
        ),
    )


class AgentToolExecutor:
    """Strict allowlist executor with optional synthetic-draft persistence.

    The default configuration remains read-only. Weather lookup is enabled
    only when a provider is explicitly injected for a synthetic session. Draft
    persistence is enabled only when a local PlanDraftStore is injected.
    """

    def __init__(
        self,
        session: AgentSession,
        *,
        max_tool_calls: int = MAX_TOOL_CALLS_PER_SESSION,
        draft_store: PlanDraftStore | None = None,
        weather_fetcher: Callable[[float, float], dict[str, Any]] | None = None,
    ) -> None:
        if max_tool_calls < 1:
            raise ValueError("max_tool_calls must be positive")
        self.session = session
        self.max_tool_calls = max_tool_calls
        self.draft_store = draft_store
        weather_enabled = (
            weather_fetcher is not None
            and session.data_provenance == "synthetic"
            and session.simulation is True
            and session.collection_mode == "simulation"
        )
        self.weather_fetcher = weather_fetcher if weather_enabled else None
        self._weather_result: dict[str, Any] | None = None
        vehicle_codes = tuple(sorted(
            vehicle.code for vehicle in session.planning.vehicles
        ))
        definitions = list(_tool_definitions(
            vehicle_codes,
            collection_mode=session.collection_mode,
            data_provenance=session.data_provenance,
            routing_mode=session.routing_mode,
        ))
        if weather_enabled:
            definitions.append(ToolDefinition(
                name="get_operational_weather",
                description=(
                    "Fetch current weather and a six-hour precipitation outlook from the real "
                    "Open-Meteo Forecast API for the centroid of this synthetic scenario. "
                    "This is context only: it must not change route costs, solver objectives, "
                    "hard constraints, eligibility, or validation. Use it when weather is "
                    "relevant to the collection/recovery goal or explicitly requested. "
                    "Only synthetic scenario coordinates are sent."
                ),
                parameters={
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                },
            ))
        if draft_store is not None:
            definitions.append(ToolDefinition(
                name="save_plan_draft",
                description=(
                    "Persist an independently validated synthetic DAWR plan as a durable "
                    "draft for human review. A recovery plan must first be compared with "
                    "its validated baseline using compare_plan_scenarios. This writes only "
                    "to the local demo draft store. It does not approve, activate, dispatch, "
                    "or authorize execution."
                ),
                parameters={
                    "type": "object",
                    "properties": {"plan_id": {"type": "string"}},
                    "required": ["plan_id"],
                    "additionalProperties": False,
                },
            ))
        self._definitions = {item.name: item for item in definitions}
        self._seen_call_ids: set[str] = set()
        self._attempt_count = 0

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(
            ToolDefinition(item.name, item.description, deepcopy(item.parameters))
            for item in self._definitions.values()
        )

    @property
    def tool_names(self) -> frozenset[str]:
        return frozenset(self._definitions)

    @property
    def remaining_tool_calls(self) -> int:
        return max(0, self.max_tool_calls - self._attempt_count)

    def execute(
        self,
        tool_name: str,
        arguments: str | Mapping[str, Any] | None,
        *,
        call_id: str | None = None,
    ) -> ToolExecutionResult:
        actual_call_id = (
            call_id
            if isinstance(call_id, str) and call_id.strip()
            else str(uuid4())
        )
        started_at = datetime.now(timezone.utc).isoformat()
        started_clock = perf_counter()
        safe_arguments: dict[str, Any] = {}

        def finish(
            ok: bool,
            output: dict[str, Any],
            error_code: str | None = None,
        ) -> ToolExecutionResult:
            duration_ms = round((perf_counter() - started_clock) * 1000, 3)
            audit_status = (
                "success"
                if ok
                else "failed"
                if error_code in {
                    "planning_failed", "tool_execution_error", "external_service_unavailable"
                }
                else "rejected"
            )
            self.session.audit.append(ToolCallAudit(
                call_id=actual_call_id,
                tool_name=tool_name,
                arguments=safe_arguments,
                status=audit_status,
                error_code=error_code,
                started_at=started_at,
                duration_ms=duration_ms,
            ))
            return ToolExecutionResult(
                call_id=actual_call_id,
                tool_name=tool_name,
                ok=ok,
                output=output,
                error_code=error_code,
            )

        if call_id is not None and (
            not isinstance(call_id, str)
            or not call_id.strip()
            or len(call_id) > 128
        ):
            return finish(False, {"message": "Invalid tool call ID."}, "invalid_call_id")

        if not isinstance(tool_name, str) or not tool_name.strip():
            return finish(False, {"message": "Invalid tool name."}, "unknown_tool")

        if self._attempt_count >= self.max_tool_calls:
            return ToolExecutionResult(
                call_id=actual_call_id,
                tool_name=tool_name,
                ok=False,
                output={"message": "Tool-call limit reached for this session."},
                error_code="tool_limit_exceeded",
            )
        self._attempt_count += 1

        if actual_call_id in self._seen_call_ids:
            return finish(False, {"message": "Duplicate tool call ID."}, "duplicate_call_id")
        self._seen_call_ids.add(actual_call_id)

        definition = self._definitions.get(tool_name)
        if definition is None:
            return finish(False, {"message": "Tool is not allowlisted."}, "unknown_tool")

        try:
            parsed = self._parse_arguments(arguments)
            self._validate_arguments(parsed, definition.parameters)
            safe_arguments = parsed
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return finish(False, {"message": str(exc)}, "invalid_arguments")

        try:
            if tool_name == "get_collection_status":
                output = self._get_collection_status()
            elif tool_name == "preview_collection_plan":
                output = self._preview_collection_plan()
            elif tool_name == "simulate_vehicle_failure":
                output = self._simulate_vehicle_failure(parsed["vehicle_code"])
            elif tool_name == "compare_plan_scenarios":
                output = self._compare_plan_scenarios(
                    parsed["baseline_plan_id"],
                    parsed["recovery_plan_id"],
                )
            elif tool_name == "get_operational_weather" and self.weather_fetcher is not None:
                output = self._get_operational_weather()
            elif tool_name == "save_plan_draft" and self.draft_store is not None:
                output = self._save_plan_draft(parsed["plan_id"])
            else:  # Defensive: registry and dispatcher must stay aligned.
                return finish(False, {"message": "Tool has no executor."}, "tool_not_implemented")
        except _ToolPreconditionError as exc:
            return finish(False, {"message": str(exc)}, "precondition_failed")
        except _PlanningExecutionError as exc:
            return finish(False, {"message": str(exc)}, "planning_failed")
        except _ExternalServiceError as exc:
            return finish(False, {"message": str(exc)}, "external_service_unavailable")
        except Exception:  # Keep internals out of model-visible output.
            return finish(
                False,
                {"message": "Tool execution failed; inspect the local diagnostic log."},
                "tool_execution_error",
            )

        return finish(True, output)

    @staticmethod
    def _parse_arguments(arguments: str | Mapping[str, Any] | None) -> dict[str, Any]:
        if arguments is None:
            return {}
        if isinstance(arguments, str):
            if len(arguments.encode("utf-8")) > MAX_ARGUMENTS_BYTES:
                raise ValueError("Tool arguments exceed the size limit.")
            value = json.loads(arguments)
        elif isinstance(arguments, Mapping):
            try:
                encoded = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise TypeError("Tool arguments must contain JSON-compatible values.") from exc
            if len(encoded) > MAX_ARGUMENTS_BYTES:
                raise ValueError("Tool arguments exceed the size limit.")
            value = dict(arguments)
        else:
            raise TypeError("Tool arguments must be a JSON object or encoded JSON object.")
        if not isinstance(value, dict):
            raise TypeError("Tool arguments must be a JSON object.")
        return value

    @staticmethod
    def _validate_arguments(
        arguments: dict[str, Any],
        schema: dict[str, Any],
    ) -> None:
        if schema.get("type") != "object":
            raise ValueError("Unsupported tool schema.")
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))
        supplied = set(arguments)
        missing = required - supplied
        extra = supplied - set(properties)
        if missing:
            raise ValueError(f"Missing required arguments: {sorted(missing)}")
        if extra and schema.get("additionalProperties") is False:
            raise ValueError(f"Unexpected arguments: {sorted(extra)}")

        for name, value in arguments.items():
            spec = properties[name]
            expected_type = spec.get("type")
            if expected_type == "string" and not isinstance(value, str):
                raise TypeError(f"Argument {name!r} must be a string.")
            if expected_type == "string" and not value.strip():
                raise ValueError(f"Argument {name!r} cannot be blank.")
            allowed = spec.get("enum")
            if allowed is not None and value not in allowed:
                raise ValueError(f"Argument {name!r} is not an allowed value.")

    def _get_operational_weather(self) -> dict[str, Any]:
        if self.weather_fetcher is None:
            raise _ToolPreconditionError("Weather integration is not enabled for this session.")
        if (
            self.session.data_provenance != "synthetic"
            or self.session.simulation is not True
            or self.session.collection_mode != "simulation"
        ):
            raise _ToolPreconditionError(
                "Weather lookup is restricted to the synthetic demonstration scenario."
            )
        if self._weather_result is not None:
            return deepcopy(self._weather_result)

        try:
            if self.session.weather_coordinate_builder is not None:
                coordinates = self.session.weather_coordinate_builder()
            elif self.session.coordinate_builder is not None:
                coordinates = self.session.coordinate_builder(self.session.planning)
            else:
                from src.demo_scenarios import build_vehicle_failure_demo_matrix
                _, coordinates = build_vehicle_failure_demo_matrix(self.session.planning)
        except (TypeError, ValueError) as exc:
            raise _ToolPreconditionError(
                "Synthetic scenario coordinates are unavailable for weather context."
            ) from exc
        if not coordinates:
            raise _ToolPreconditionError("Synthetic scenario has no coordinates for weather context.")

        latitude = sum(item.latitude for item in coordinates) / len(coordinates)
        longitude = sum(item.longitude for item in coordinates) / len(coordinates)
        try:
            result = self.weather_fetcher(latitude, longitude)
        except Exception as exc:
            raise _ExternalServiceError(
                f"Open-Meteo weather context is unavailable ({type(exc).__name__})."
            ) from exc
        if not isinstance(result, dict) or result.get("provider") != "Open-Meteo Forecast API":
            raise _ExternalServiceError("Open-Meteo returned an invalid weather result.")
        if result.get("location_scope") != "synthetic_scenario_centroid":
            raise _ExternalServiceError("Weather result did not match the synthetic location scope.")
        self._weather_result = deepcopy(result)
        return deepcopy(result)

    def _get_collection_status(self) -> dict[str, Any]:
        planning = self.session.planning
        try:
            snapshot_age = self.session.ensure_snapshot_fresh()
        except ValueError as exc:
            raise _ToolPreconditionError(str(exc)) from exc

        total_demand = sum(
            (job.pickup_liters for job in planning.jobs),
            Decimal("0"),
        )
        captured_at = (
            self.session.snapshot_captured_at.isoformat()
            if self.session.snapshot_captured_at is not None
            else datetime.now(timezone.utc).isoformat()
        )
        live_session = self.session.collection_mode == "live"
        has_eligible_jobs = bool(planning.jobs)
        decisions = getattr(planning, "decisions", None)
        if decisions is None:
            # Minimal synthetic sessions may omit collection-decision history.
            # LIVE data must include it so provenance exclusions cannot be hidden.
            if live_session:
                raise _ToolPreconditionError(
                    "LIVE planning input is missing collection decisions."
                )
            decisions = ()
        provenance_excluded_count = sum(
            getattr(decision.reason, "value", decision.reason)
            in {"source_not_allowed", "invalid_source"}
            for decision in decisions
        )
        if has_eligible_jobs:
            planning_readiness = (
                "ready_with_provenance_exclusions"
                if provenance_excluded_count
                else "ready"
            )
        elif provenance_excluded_count:
            planning_readiness = "blocked_by_data_provenance"
        else:
            planning_readiness = "no_collection_required"
        return {
            "scenario_id": self.session.scenario_id,
            "scenario_name": self.session.scenario_name,
            "data_provenance": self.session.data_provenance,
            "source_trust": (
                "database_source_label_only; sensor identity is not independently attested"
                if live_session else "synthetic_fixture"
            ),
            "collection_mode": self.session.collection_mode,
            "simulation": self.session.simulation,
            "execution_authorized": False,
            "plan_persistence": "in_memory_session_only",
            "routing_mode": self.session.routing_mode,
            "fixture_sha256": self.session.fixture_sha256,
            "captured_at": captured_at,
            "snapshot_age_seconds": snapshot_age,
            "source_counts": dict(self.session.source_counts),
            "job_count": len(planning.jobs),
            "planning_readiness": planning_readiness,
            "planning_blocked_reason": (
                "Threshold-reaching observations were rejected by the selected source policy."
                if planning_readiness == "blocked_by_data_provenance"
                else None
            ),
            "provenance_excluded_count": provenance_excluded_count,
            "eligible_job_source_counts": {
                source: sum(
                    getattr(job, "source", None) == source
                    for job in planning.jobs
                )
                for source in sorted({getattr(job, "source", "unknown") for job in planning.jobs})
            },
            "total_demand_liters": _decimal_text(total_demand),
            "jobs": [
                {
                    "container_id": job.container_id,
                    "code": job.code,
                    "node_id": job.node_id,
                    "pickup_liters": _decimal_text(job.pickup_liters),
                    "source": getattr(job, "source", "synthetic"),
                    "eligibility": (
                        "eligible_by_live_source_policy"
                        if live_session else "eligible_in_synthetic_fixture"
                    ),
                }
                for job in planning.jobs
            ],
            "available_vehicles": [
                {
                    "code": vehicle.code,
                    "capacity_liters": vehicle.spec.capacity_liters,
                    "max_reloads": vehicle.spec.max_reloads,
                    "shift_limit_minutes": vehicle.spec.shift_limit_minutes,
                }
                for vehicle in planning.vehicles
            ],
            "excluded_vehicles": [
                {"code": vehicle.code, "reason": vehicle.reason}
                for vehicle in planning.excluded_vehicles
            ],
        }

    def _run_and_store_plan(self, planning: Any, kind: str) -> dict[str, Any]:
        try:
            snapshot_age = self.session.ensure_snapshot_fresh()
        except ValueError as exc:
            raise _ToolPreconditionError(str(exc)) from exc
        source_snapshot_fingerprint = self.session.source_snapshot_fingerprint()
        matrix_capture: dict[str, Any] = {}

        def capture_matrix(plan_input: Any):
            matrix, coordinates = self.session.matrix_builder(plan_input)
            matrix_capture["matrix"] = matrix
            matrix_capture["coordinates"] = tuple(coordinates)
            return matrix, coordinates

        try:
            outcome = self.session.plan_runner(planning, capture_matrix)
        except Exception as exc:
            raise _PlanningExecutionError(
                f"Planning could not complete ({type(exc).__name__})."
            ) from exc
        try:
            # Routing/optimization can outlive the initial freshness window.
            # Never return a plan based on a snapshot that expired mid-run.
            snapshot_age = self.session.ensure_snapshot_fresh()
        except ValueError as exc:
            raise _ToolPreconditionError(str(exc)) from exc
        if self.session.source_snapshot_fingerprint() != source_snapshot_fingerprint:
            raise _ToolPreconditionError(
                "Planning source snapshot changed during optimization; capture a new snapshot and retry."
            )

        simulation = self.session.simulation or kind == "recovery"
        snapshot_captured_at = (
            self.session.snapshot_captured_at.isoformat()
            if self.session.snapshot_captured_at is not None else None
        )
        if not outcome.valid:
            return {
                "status": outcome.status,
                "valid": False,
                "solver": outcome.solver,
                "reasons": list(outcome.reasons),
                "warnings": list(getattr(outcome, "warnings", ())),
                "data_provenance": self.session.data_provenance,
                "collection_mode": self.session.collection_mode,
                "simulation": simulation,
                "execution_authorized": False,
                "snapshot_captured_at": snapshot_captured_at,
                "snapshot_age_seconds": snapshot_age,
            }

        plan_id = self.session.next_plan_id(kind)
        artifact = PlanArtifact(
            plan_id=plan_id,
            kind=kind,
            planning=planning,
            outcome=outcome,
            created_at=datetime.now(timezone.utc).isoformat(),
            source_snapshot_fingerprint=source_snapshot_fingerprint,
            routing_mode=self.session.routing_mode,
            data_provenance=self.session.data_provenance,
            collection_mode=self.session.collection_mode,
            simulation=simulation,
            execution_authorized=False,
            snapshot_captured_at=snapshot_captured_at,
            routing_matrix=matrix_capture.get("matrix"),
            routing_coordinates=matrix_capture.get("coordinates", ()),
        )
        self.session.plans[plan_id] = artifact
        return _serialize_plan(artifact)

    def _preview_collection_plan(self) -> dict[str, Any]:
        if any(item.kind == "baseline" for item in self.session.plans.values()):
            raise _ToolPreconditionError(
                "A baseline plan already exists in this session; use its plan ID."
            )
        # PlanningService owns the no-job distinction: no collection required
        # versus all threshold-reaching observations rejected by source policy.
        # Its capacity screen returns before matrix construction or solver use.
        return self._run_and_store_plan(self.session.planning, "baseline")

    def _simulate_vehicle_failure(self, vehicle_code: str) -> dict[str, Any]:
        try:
            self.session.ensure_snapshot_fresh()
        except ValueError as exc:
            raise _ToolPreconditionError(str(exc)) from exc
        baseline = next(
            (item for item in self.session.plans.values() if item.kind == "baseline"),
            None,
        )
        if baseline is None:
            raise _ToolPreconditionError(
                "Run preview_collection_plan and obtain a validated baseline first."
            )
        if not baseline.outcome.valid:
            raise _ToolPreconditionError("The baseline plan is not validated.")

        if vehicle_code not in {item.code for item in self.session.planning.vehicles}:
            raise _ToolPreconditionError("Vehicle is not available in the baseline scenario.")

        try:
            recovery_planning = self.session.failure_transform(
                self.session.planning,
                vehicle_code,
            )
        except ValueError as exc:
            raise _ToolPreconditionError(str(exc)) from exc

        result = self._run_and_store_plan(recovery_planning, "recovery")
        result["simulated_event"] = "vehicle_unavailable_before_route_execution"
        result["vehicle_code"] = vehicle_code
        return result

    def _save_plan_draft(self, plan_id: str) -> dict[str, Any]:
        if self.draft_store is None:
            raise _ToolPreconditionError("Draft persistence is not enabled for this session.")
        try:
            self.session.ensure_snapshot_fresh()
        except ValueError as exc:
            raise _ToolPreconditionError(str(exc)) from exc

        artifact = self.session.plans.get(plan_id)
        if artifact is None:
            raise _ToolPreconditionError("Plan ID is unknown in this session.")
        if not artifact.outcome.valid or artifact.outcome.validation is None:
            raise _ToolPreconditionError("Only an independently validated plan can be saved.")
        if artifact.outcome.validation.valid is not True:
            raise _ToolPreconditionError("Independent plan validation did not pass.")
        if (
            artifact.simulation is not True
            or artifact.data_provenance != "synthetic"
            or artifact.collection_mode != "simulation"
            or artifact.execution_authorized is not False
        ):
            raise _ToolPreconditionError(
                "The local draft action accepts synthetic simulation plans only."
            )

        comparison = None
        if artifact.kind == "recovery":
            comparison = self.session.comparisons.get(plan_id)
            if comparison is None:
                raise _ToolPreconditionError(
                    "A recovery plan must be compared with its validated baseline before it can be saved."
                )

        payload = _serialize_plan(artifact)
        payload["scenario_id"] = self.session.scenario_id
        payload["fixture_sha256"] = self.session.fixture_sha256
        if comparison is not None:
            payload["decision_evidence"] = {
                "comparison": deepcopy(comparison),
                "human_review_required": True,
                "execution_authorized": False,
            }
        payload["scenario_name"] = self.session.scenario_name
        payload["agent_session_id"] = self.session.session_id
        payload["agent_tool_trace"] = [
            {
                "call_id": item.call_id,
                "tool_name": item.tool_name,
                "arguments": item.arguments,
                "status": item.status,
                "error_code": item.error_code,
                "started_at": item.started_at,
                "duration_ms": item.duration_ms,
            }
            for item in self.session.audit
        ]
        # Recovery planning is a derived input that deliberately excludes the
        # failed vehicle. Freshness must remain bound to the immutable source
        # snapshot captured when the plan was generated, not that transformed
        # vehicle set; otherwise every valid recovery draft is falsely stale.
        current_source_fingerprint = self.session.source_snapshot_fingerprint()
        if current_source_fingerprint != artifact.source_snapshot_fingerprint:
            raise _ToolPreconditionError(
                "Planning source snapshot changed after this plan was generated; regenerate the plan."
            )
        fingerprint = artifact.source_snapshot_fingerprint
        try:
            draft = self.draft_store.create_draft(
                payload,
                snapshot_fingerprint=fingerprint,
                actor="dawr_agent",
            )
        except (DraftConflictError, TypeError, ValueError) as exc:
            raise _ToolPreconditionError(str(exc)) from exc
        except Exception as exc:
            # Keep storage internals and local paths out of model-visible output.
            raise _PlanningExecutionError(
                f"Plan draft could not be persisted ({type(exc).__name__})."
            ) from exc

        return {
            "draft_id": draft["draft_id"],
            "plan_id": draft["plan_id"],
            "scenario_id": draft["scenario_id"],
            "status": draft["status"],
            "version": draft["version"],
            "snapshot_fingerprint": draft["snapshot_fingerprint"],
            "payload_sha256": draft["payload_sha256"],
            "approval_scope": draft["approval_scope"],
            "execution_authorized": False,
            "message": "Validated synthetic plan saved; awaiting explicit human review.",
        }

    def _compare_plan_scenarios(
        self,
        baseline_plan_id: str,
        recovery_plan_id: str,
    ) -> dict[str, Any]:
        try:
            self.session.ensure_snapshot_fresh()
        except ValueError as exc:
            raise _ToolPreconditionError(str(exc)) from exc
        baseline = self.session.plans.get(baseline_plan_id)
        recovery = self.session.plans.get(recovery_plan_id)
        if baseline is None or recovery is None:
            raise _ToolPreconditionError("One or both plan IDs are unknown in this session.")
        if baseline.kind != "baseline" or recovery.kind != "recovery":
            raise _ToolPreconditionError("Expected a baseline plan and a recovery plan.")
        if (
            baseline.data_provenance != recovery.data_provenance
            or baseline.snapshot_captured_at != recovery.snapshot_captured_at
        ):
            raise _ToolPreconditionError(
                "Plans must originate from the same captured data snapshot."
            )

        before = _plan_metrics(baseline)
        after = _plan_metrics(recovery)
        before_assignments = before["assignments"]
        after_assignments = after["assignments"]
        reassigned = [
            {
                "container_id": container_id,
                "from_vehicle": before_assignments[container_id],
                "to_vehicle": after_assignments[container_id],
            }
            for container_id in sorted(set(before_assignments) & set(after_assignments))
            if before_assignments[container_id] != after_assignments[container_id]
        ]
        unassigned = sorted(set(before_assignments) - set(after_assignments))
        newly_assigned = sorted(set(after_assignments) - set(before_assignments))

        def delta(after_value: float, before_value: float) -> dict[str, float | None]:
            raw_delta = after_value - before_value
            absolute = round(raw_delta, 3)
            percent = (
                None
                if before_value == 0
                else round(raw_delta / before_value * 100, 2)
            )
            return {"absolute": absolute, "percent": percent}

        def public_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
            return {
                **{key: value for key, value in metrics.items() if key != "assignments"},
                "total_vehicle_minutes": round(metrics["total_vehicle_minutes"], 3),
                "fleet_makespan_minutes": round(metrics["fleet_makespan_minutes"], 3),
                "total_distance_km": round(metrics["total_distance_km"], 3),
            }

        comparison_result = {
            "baseline_plan_id": baseline_plan_id,
            "recovery_plan_id": recovery_plan_id,
            "data_provenance": baseline.data_provenance,
            "collection_mode": baseline.collection_mode,
            "simulation": recovery.simulation,
            "execution_authorized": False,
            "snapshot_captured_at": baseline.snapshot_captured_at,
            "removed_vehicles": [
                {
                    "vehicle_code": item.code,
                    "reason": item.reason,
                }
                for item in recovery.planning.excluded_vehicles
                if item.code not in {vehicle.code for vehicle in baseline.planning.excluded_vehicles}
            ],
            "baseline": public_metrics(before),
            "recovery": public_metrics(after),
            "delta": {
                "total_vehicle_minutes": delta(
                    after["total_vehicle_minutes"],
                    before["total_vehicle_minutes"],
                ),
                "fleet_makespan_minutes": delta(
                    after["fleet_makespan_minutes"],
                    before["fleet_makespan_minutes"],
                ),
                "total_distance_km": delta(
                    after["total_distance_km"],
                    before["total_distance_km"],
                ),
                "route_count": after["route_count"] - before["route_count"],
                "served_job_count": after["served_job_count"] - before["served_job_count"],
            },
            "reassigned_jobs": reassigned,
            "unassigned_jobs": unassigned,
            "newly_assigned_jobs": newly_assigned,
            "both_plans_independently_validated": True,
        }
        self.session.comparisons[recovery_plan_id] = deepcopy(comparison_result)
        return comparison_result


class _ToolPreconditionError(Exception):
    pass


class _PlanningExecutionError(Exception):
    pass


class _ExternalServiceError(Exception):
    pass
