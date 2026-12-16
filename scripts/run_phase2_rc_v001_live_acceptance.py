"""Offline checks from the V001 acceptance harness for the supplied unit tests.

This module only validates existing response data. The network runner and
live entry point are intentionally excluded from the competition package.
"""
from __future__ import annotations

from typing import Any

SCENARIO_ID = "synthetic_vehicle_failure_osrm_v1"

ROUTING_MODE = "osrm_driving"

DEFAULT_MODEL = "gpt-6.2-sol"

def validate_v001_payload(payload: dict[str, Any]) -> list[str]:
    """Return acceptance failures for a completed V001 Agent API response."""
    errors: list[str] = []
    if payload.get("status") != "completed":
        errors.append("Agent run status is not completed")
    if payload.get("provider") != "openai":
        errors.append("Provider is not OpenAI")
    if payload.get("model") != DEFAULT_MODEL:
        errors.append("Unexpected model")
    if payload.get("scenario_id") != SCENARIO_ID:
        errors.append("Unexpected scenario")
    if payload.get("routing_mode") != ROUTING_MODE:
        errors.append("Routing mode is not OSRM driving")
    if payload.get("simulation") is not True or payload.get("data_provenance") != "synthetic":
        errors.append("Run is not explicitly synthetic")
    if payload.get("execution_authorized") is not False:
        errors.append("Execution authority must remain false")
    if payload.get("dispatch_available") is not False:
        errors.append("Dispatch must remain unavailable")

    audit = payload.get("tool_audit")
    results = payload.get("tool_results")
    if not isinstance(audit, list) or not isinstance(results, list):
        errors.append("Tool audit/results are missing")
        return errors
    if not audit or len(audit) > 12:
        errors.append("Tool-call count is empty or exceeds the session limit")
    if any(item.get("status") != "success" for item in audit if isinstance(item, dict)):
        errors.append("At least one tool call did not succeed")

    required = {
        "get_operational_weather",
        "preview_collection_plan",
        "simulate_vehicle_failure",
        "compare_plan_scenarios",
        "save_plan_draft",
    }
    successful = {
        item.get("tool_name")
        for item in results
        if isinstance(item, dict) and item.get("ok") is True
    }
    missing = sorted(required - successful)
    if missing:
        errors.append("Missing successful tools: " + ", ".join(missing))

    names = [item.get("tool_name") for item in audit if isinstance(item, dict)]
    try:
        preview_index = names.index("preview_collection_plan")
        failure_index = names.index("simulate_vehicle_failure")
        compare_index = names.index("compare_plan_scenarios")
        save_index = names.index("save_plan_draft")
        if not preview_index < failure_index < compare_index < save_index:
            errors.append("Baseline/failure/compare/save order is invalid")
        if save_index != len(names) - 1:
            errors.append("save_plan_draft was not the final Agent tool call")
        for unique_name in (
            "preview_collection_plan",
            "simulate_vehicle_failure",
            "compare_plan_scenarios",
            "save_plan_draft",
        ):
            if names.count(unique_name) != 1:
                errors.append(f"Expected exactly one {unique_name} tool call")
    except ValueError:
        errors.append("Required planning tool order is incomplete")

    failure_calls = [
        item for item in audit
        if isinstance(item, dict) and item.get("tool_name") == "simulate_vehicle_failure"
    ]
    failure_arguments = failure_calls[0].get("arguments") if len(failure_calls) == 1 else None
    if (
        len(failure_calls) != 1
        or not isinstance(failure_arguments, dict)
        or failure_arguments.get("vehicle_code") != "V001"
    ):
        errors.append("The Agent did not simulate exactly one V001 failure")

    by_name: dict[str, list[dict[str, Any]]] = {}
    for item in results:
        if isinstance(item, dict) and isinstance(item.get("output"), dict):
            by_name.setdefault(item.get("tool_name", ""), []).append(item["output"])

    def last_output(name: str) -> dict[str, Any]:
        values = by_name.get(name, [])
        return values[-1] if values else {}

    baseline = last_output("preview_collection_plan")
    recovery = last_output("simulate_vehicle_failure")
    comparison = last_output("compare_plan_scenarios")
    weather = last_output("get_operational_weather")
    saved = last_output("save_plan_draft")

    for label, plan in (("baseline", baseline), ("recovery", recovery)):
        if plan.get("valid") is not True or plan.get("validation", {}).get("valid") is not True:
            errors.append(f"{label} plan did not pass independent validation")
        if plan.get("matrix_source") != "osrm_driving":
            errors.append(f"{label} plan did not use OSRM driving")
    if baseline.get("served_job_count") != 18:
        errors.append("Baseline did not serve all 18 fixture jobs")
    if recovery.get("served_job_count") != 18:
        errors.append("V001 recovery did not serve all 18 fixture jobs")
    if recovery.get("vehicle_code") != "V001":
        errors.append("Recovery output does not identify V001")
    if comparison.get("both_plans_independently_validated") is not True:
        errors.append("Plan comparison did not confirm both validations")
    if comparison.get("unassigned_jobs"):
        errors.append("Comparison contains unassigned jobs")
    if weather.get("provider") != "Open-Meteo Forecast API":
        errors.append("Open-Meteo result is missing or invalid")
    if weather.get("operational_effect") != "context_only_no_solver_or_policy_effect":
        errors.append("Weather context boundary is not explicit")

    external_names = {
        item.get("name")
        for item in payload.get("external_tools_used", [])
        if isinstance(item, dict)
    }
    if external_names != {"OSRM Table API", "Open-Meteo Forecast API"}:
        errors.append("Both external integrations were not verified in this run")
    if payload.get("external_tool_count") != 2:
        errors.append("External integration count is not two")

    drafts = payload.get("drafts")
    if not isinstance(drafts, list) or len(drafts) != 1:
        errors.append("Exactly one draft was not persisted")
    elif drafts[0].get("status") != "pending_approval":
        errors.append("Saved draft is not pending human review")
    elif drafts[0].get("execution_authorized") is not False:
        errors.append("Saved draft must not authorize execution")

    rounds = payload.get("model_rounds")
    if not isinstance(rounds, int) or not 1 <= rounds <= 6:
        errors.append("Model round count is outside DAWR's bounded runtime")
    usage = payload.get("usage", {})
    if not isinstance(usage, dict) or usage.get("total_tokens", 0) <= 0:
        errors.append("OpenAI token usage was not recorded")
    return errors

def validate_v001_route_map(payload: dict[str, Any]) -> list[str]:
    """Validate map geometry separately from the paid Agent-run acceptance."""
    errors: list[str] = []
    route_map = payload.get("route_map")
    if not isinstance(route_map, dict) or route_map.get("status") != "ready":
        status = route_map.get("status") if isinstance(route_map, dict) else "missing"
        errors.append(f"Route map is not ready (status={status})")
        return errors
    if route_map.get("provider") != "OSRM Route API":
        errors.append("Route geometry provider is not OSRM Route API")
    if route_map.get("data_provenance") != "synthetic":
        errors.append("Route map provenance is not explicitly synthetic")
    if route_map.get("matrix_source") != "osrm_driving":
        errors.append("Route map is not tied to the OSRM driving matrix")
    if route_map.get("matrix_reconciliation_passed") is not True:
        errors.append("Route map did not reconcile with the planning matrix")

    plans = route_map.get("plans")
    if not isinstance(plans, dict):
        errors.append("Route map baseline/recovery payload is missing")
        return errors
    for kind, expected_routes in (("baseline", 3), ("recovery", 2)):
        plan = plans.get(kind)
        if not isinstance(plan, dict) or not isinstance(plan.get("routes"), list):
            errors.append(f"Route map {kind} routes are missing")
            continue
        routes = plan["routes"]
        if len(routes) != expected_routes:
            errors.append(
                f"Route map {kind} route count is {len(routes)}, expected {expected_routes}"
            )
        for route in routes:
            vehicle = route.get("vehicle_code", "unknown") if isinstance(route, dict) else "unknown"
            if not isinstance(route, dict):
                errors.append(f"Route map {kind} contains an invalid route")
                continue
            geometry = route.get("geometry")
            if (
                not isinstance(geometry, dict)
                or geometry.get("type") != "LineString"
                or not isinstance(geometry.get("coordinates"), list)
                or len(geometry["coordinates"]) < 2
            ):
                errors.append(f"Route geometry is invalid for {kind}/{vehicle}")
            sequence = route.get("node_sequence")
            waypoints = route.get("waypoints")
            if not isinstance(sequence, list) or not isinstance(waypoints, list) or len(sequence) != len(waypoints):
                errors.append(f"Solver waypoint sequence mismatch for {kind}/{vehicle}")
            if not isinstance(route.get("matrix_reconciliation"), dict) or route["matrix_reconciliation"].get("passed") is not True:
                errors.append(f"Matrix reconciliation failed for {kind}/{vehicle}")
            legs = route.get("legs")
            if not isinstance(legs, list) or any(not isinstance(leg, dict) or leg.get("matched") is not True for leg in legs):
                errors.append(f"One or more route legs are not reconciled for {kind}/{vehicle}")
            request_ms = route.get("request_duration_ms")
            if not isinstance(request_ms, (int, float)) or request_ms < 0 or round(request_ms, 3) != request_ms:
                errors.append(f"Route API timing is missing or imprecise for {kind}/{vehicle}")

    timing = payload.get("timing", {})
    route_geometry_ms = timing.get("route_geometry_ms") if isinstance(timing, dict) else None
    if not isinstance(route_geometry_ms, (int, float)) or route_geometry_ms < 0 or round(route_geometry_ms, 3) != route_geometry_ms:
        errors.append("Total route-geometry timing is missing or not recorded to 0.001 ms")
    return errors
