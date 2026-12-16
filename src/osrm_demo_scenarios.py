"""Deterministic synthetic scenario fixtures for real OSRM integration tests.

The fixture uses published Irbid intersection coordinates only as synthetic
road-access anchors. Jobs, containers, vehicles, and depots are synthetic.
It does not access PostgreSQL, call an LLM, or persist operational state.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from src.collection_policy import CollectionMode
from src.dawr_domain import NodeCoordinate, VehicleSpec
from src.demo_scenarios import create_vehicle_unavailable_snapshot
from src.planning_input import CollectionJob, PlanningInput, PlanningVehicle
from src.travel_matrix import required_node_ids


OSRM_DEMO_SCENARIO_ID = "synthetic_vehicle_failure_osrm_v1"
OSRM_DEMO_FAILED_VEHICLE_CODE = "V002"
OSRM_DEMO_FIXTURE_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "simulation"
    / "osrm_integration_fixture_v1.json"
)


@dataclass(frozen=True, slots=True)
class OSRMIntegrationScenario:
    """Immutable planning input and failure target for the OSRM fixture."""

    planning: PlanningInput
    failed_vehicle_code: str
    scenario_id: str = OSRM_DEMO_SCENARIO_ID


def _read_fixture(path: Path = OSRM_DEMO_FIXTURE_PATH) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to load OSRM integration fixture: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("OSRM integration fixture root must be an object")
    return payload


def _required_mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"Fixture field {field!r} must be an object")
    return value


def _required_list(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"Fixture field {field!r} must be a list")
    return value


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"Fixture field {field!r} must be a decimal value")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Fixture field {field!r} is not a decimal value") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError(f"Fixture field {field!r} must be finite and positive")
    return result


def _integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Fixture field {field!r} must be an integer")
    return value


def _load_and_validate() -> tuple[dict[str, Any], dict[str, NodeCoordinate], PlanningInput]:
    payload = _read_fixture()
    metadata = _required_mapping(payload.get("metadata"), "metadata")

    if metadata.get("scenario_id") != OSRM_DEMO_SCENARIO_ID:
        raise ValueError("Unexpected OSRM integration scenario ID")
    if metadata.get("schema_version") != 1:
        raise ValueError("Unsupported OSRM integration fixture schema version")
    if metadata.get("collection_mode") != CollectionMode.SIMULATION.value:
        raise ValueError("OSRM integration fixture must use simulation mode")
    if metadata.get("data_provenance") != "synthetic":
        raise ValueError("OSRM integration fixture must declare synthetic provenance")
    if metadata.get("operational_use_authorized") is not False:
        raise ValueError("OSRM integration fixture cannot authorize operational use")
    if metadata.get("coordinate_provenance") != "published_intersection_references_used_as_synthetic_access_anchors":
        raise ValueError("OSRM integration fixture has an unsupported coordinate provenance")
    if metadata.get("live_container_locations") is not False or metadata.get("live_depot_locations") is not False:
        raise ValueError("OSRM integration fixture cannot claim live container or depot locations")
    if metadata.get("failed_vehicle_code") != OSRM_DEMO_FAILED_VEHICLE_CODE:
        raise ValueError("OSRM integration fixture failure target must remain V002")

    anchors = _required_list(payload.get("anchors"), "anchors")
    coordinates: dict[str, NodeCoordinate] = {}
    anchor_roles: dict[str, str] = {}
    for index, raw_anchor in enumerate(anchors):
        anchor = _required_mapping(raw_anchor, f"anchors[{index}]")
        anchor_id = anchor.get("anchor_id")
        if not isinstance(anchor_id, str) or not anchor_id.strip():
            raise ValueError(f"anchors[{index}] has an invalid anchor_id")
        if anchor_id in coordinates:
            raise ValueError(f"Duplicate anchor ID: {anchor_id}")
        if anchor.get("role") not in {"depot", "collection"}:
            raise ValueError(f"Anchor {anchor_id!r} has an unsupported role")
        source_reference = anchor.get("source_reference")
        if not isinstance(source_reference, str) or not source_reference.strip():
            raise ValueError(f"Anchor {anchor_id!r} lacks coordinate provenance")
        coordinates[anchor_id] = NodeCoordinate(
            node_id=anchor_id,
            longitude=float(anchor["longitude"]),
            latitude=float(anchor["latitude"]),
        )
        anchor_roles[anchor_id] = anchor["role"]

    if len(coordinates) != 13:
        raise ValueError(f"Expected 13 geographic anchors, found {len(coordinates)}")
    collection_anchor_count = sum(role == "collection" for role in anchor_roles.values())
    depot_anchor_count = sum(role == "depot" for role in anchor_roles.values())
    if collection_anchor_count != _integer(metadata.get("collection_anchor_count"), "metadata.collection_anchor_count"):
        raise ValueError("Collection anchor count does not match fixture metadata")
    if depot_anchor_count != _integer(metadata.get("depot_anchor_count"), "metadata.depot_anchor_count"):
        raise ValueError("Depot anchor count does not match fixture metadata")

    raw_jobs = _required_list(payload.get("jobs"), "jobs")
    jobs: list[CollectionJob] = []
    job_node_anchors: dict[str, str] = {}
    for index, raw_job in enumerate(raw_jobs):
        job = _required_mapping(raw_job, f"jobs[{index}]")
        anchor_id = job.get("anchor_id")
        if anchor_id not in coordinates or anchor_roles.get(anchor_id) != "collection":
            raise ValueError(f"Job {job.get('code')!r} references an invalid collection anchor")
        node_id = job.get("node_id")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError(f"jobs[{index}] has an invalid node_id")
        if node_id in job_node_anchors:
            raise ValueError(f"Duplicate job node ID: {node_id}")
        job_node_anchors[node_id] = anchor_id
        jobs.append(
            CollectionJob(
                container_id=str(job["container_id"]),
                code=str(job["code"]),
                node_id=node_id,
                pickup_liters=_decimal(job.get("pickup_liters"), f"jobs[{index}].pickup_liters"),
            )
        )

    if len(jobs) != _integer(metadata.get("job_count"), "metadata.job_count"):
        raise ValueError("Job count does not match fixture metadata")
    if len(jobs) != 18:
        raise ValueError("OSRM integration fixture must contain exactly 18 jobs")
    if len({job.code for job in jobs}) != len(jobs):
        raise ValueError("Duplicate job codes")
    if len({job.container_id for job in jobs}) != len(jobs):
        raise ValueError("Duplicate container IDs")

    raw_vehicles = _required_list(payload.get("vehicles"), "vehicles")
    vehicles: list[PlanningVehicle] = []
    vehicle_codes: set[str] = set()
    for index, raw_vehicle in enumerate(raw_vehicles):
        vehicle = _required_mapping(raw_vehicle, f"vehicles[{index}]")
        code = vehicle.get("code")
        if not isinstance(code, str) or not code.strip() or code in vehicle_codes:
            raise ValueError(f"vehicles[{index}] has a missing or duplicate code")
        vehicle_codes.add(code)
        depot_ids = (
            vehicle.get("start_depot_id"),
            vehicle.get("reload_depot_id"),
            vehicle.get("end_depot_id"),
        )
        if any(
            depot_id not in coordinates or anchor_roles.get(depot_id) != "depot"
            for depot_id in depot_ids
        ):
            raise ValueError(f"Vehicle {code!r} references an invalid depot anchor")
        if len(set(depot_ids)) != 1:
            raise ValueError("This fixture requires each vehicle's start/reload/end anchor to match")
        shift_limit_minutes = _integer(
            vehicle.get("shift_limit_minutes"),
            f"vehicles[{index}].shift_limit_minutes",
        )
        if shift_limit_minutes <= 0:
            raise ValueError(f"Vehicle {code!r} has an invalid shift limit")
        vehicles.append(
            PlanningVehicle(
                code=code,
                spec=VehicleSpec(
                    vehicle_id=code,
                    capacity_liters=float(_decimal(vehicle.get("capacity_liters"), f"vehicles[{index}].capacity_liters")),
                    max_reloads=_integer(vehicle.get("max_reloads"), f"vehicles[{index}].max_reloads"),
                    shift_limit_minutes=shift_limit_minutes,
                    start_depot_id=depot_ids[0],
                    reload_depot_id=depot_ids[1],
                    end_depot_id=depot_ids[2],
                ),
            )
        )

    if len(vehicles) != _integer(metadata.get("vehicle_count"), "metadata.vehicle_count"):
        raise ValueError("Vehicle count does not match fixture metadata")
    if len(vehicles) != 3:
        raise ValueError("OSRM integration fixture must contain exactly three vehicles")
    expected_capacity = _decimal(metadata.get("vehicle_capacity_liters"), "metadata.vehicle_capacity_liters")
    expected_reloads = _integer(metadata.get("max_reloads"), "metadata.max_reloads")
    expected_shift = _integer(metadata.get("shift_limit_minutes"), "metadata.shift_limit_minutes")
    for vehicle in vehicles:
        if Decimal(str(vehicle.spec.capacity_liters)) != expected_capacity:
            raise ValueError(f"Vehicle {vehicle.code!r} capacity does not match fixture metadata")
        if vehicle.spec.max_reloads != expected_reloads:
            raise ValueError(f"Vehicle {vehicle.code!r} reload limit does not match fixture metadata")
        if vehicle.spec.shift_limit_minutes != expected_shift:
            raise ValueError(f"Vehicle {vehicle.code!r} shift limit does not match fixture metadata")

    failed_vehicle_code = metadata.get("failed_vehicle_code")
    if failed_vehicle_code not in vehicle_codes:
        raise ValueError("Failed vehicle code is not present in the fixture fleet")

    expected_depots = {vehicle.spec.start_depot_id for vehicle in vehicles}
    if expected_depots != {anchor_id for anchor_id, role in anchor_roles.items() if role == "depot"}:
        raise ValueError("Depot anchors and vehicle assignments do not match")
    used_collection_anchors = {job_node_anchors[job.node_id] for job in jobs}
    if used_collection_anchors != {anchor_id for anchor_id, role in anchor_roles.items() if role == "collection"}:
        raise ValueError("Every collection anchor must be used by at least one synthetic job")

    planning = PlanningInput(
        jobs=tuple(jobs),
        vehicles=tuple(vehicles),
        excluded_vehicles=(),
        decisions=(),
        collection_mode=CollectionMode.SIMULATION,
    )

    pickup_per_job = _decimal(metadata.get("pickup_liters_per_job"), "metadata.pickup_liters_per_job")
    if any(job.pickup_liters != pickup_per_job for job in jobs):
        raise ValueError("Every job pickup volume must match fixture metadata")
    expected_demand = pickup_per_job * len(jobs)
    actual_demand = sum((job.pickup_liters for job in jobs), Decimal("0"))
    if actual_demand != expected_demand:
        raise ValueError("Total job demand does not match fixture metadata")

    return payload, coordinates, planning


def build_osrm_integration_scenario() -> OSRMIntegrationScenario:
    """Build the immutable 18-job / 3-vehicle synthetic OSRM scenario."""
    payload, _, planning = _load_and_validate()
    metadata = payload["metadata"]
    return OSRMIntegrationScenario(
        planning=planning,
        failed_vehicle_code=str(metadata["failed_vehicle_code"]),
    )


def build_osrm_integration_coordinates(
    planning: PlanningInput,
) -> tuple[NodeCoordinate, ...]:
    """Build coordinates in the exact sorted order required by DAWR routing."""
    payload, anchor_coordinates, _ = _load_and_validate()
    fixture_jobs = {
        str(job["node_id"]): {
            "anchor_id": str(job["anchor_id"]),
            "container_id": str(job["container_id"]),
            "code": str(job["code"]),
            "pickup_liters": _decimal(job["pickup_liters"], f"job {job['code']} pickup_liters"),
        }
        for job in payload["jobs"]
    }
    fixture_vehicle_by_code = {
        str(vehicle["code"]): vehicle
        for vehicle in payload["vehicles"]
    }
    node_coordinates: dict[str, NodeCoordinate] = {}
    if len({job.node_id for job in planning.jobs}) != len(planning.jobs):
        raise ValueError("Planning input contains duplicate job node IDs")
    if planning.collection_mode != CollectionMode.SIMULATION:
        raise ValueError("OSRM integration fixture requires simulation collection mode")
    if {job.node_id for job in planning.jobs} != set(fixture_jobs):
        raise ValueError("Planning input must contain the complete OSRM fixture job set")

    for job in planning.jobs:
        fixture_job = fixture_jobs.get(job.node_id)
        if fixture_job is None:
            raise ValueError(f"Unknown OSRM fixture job node: {job.node_id}")
        if (
            job.container_id != fixture_job["container_id"]
            or job.code != fixture_job["code"]
            or job.pickup_liters != fixture_job["pickup_liters"]
        ):
            raise ValueError(f"Planning job {job.code!r} does not match the OSRM fixture contract")
        anchor_id = fixture_job["anchor_id"]
        anchor = anchor_coordinates[anchor_id]
        node_coordinates[job.node_id] = NodeCoordinate(
            node_id=job.node_id,
            longitude=anchor.longitude,
            latitude=anchor.latitude,
        )

    if len({vehicle.code for vehicle in planning.vehicles}) != len(planning.vehicles):
        raise ValueError("Planning input contains duplicate vehicle codes")
    vehicle_codes = {vehicle.code for vehicle in planning.vehicles}
    all_vehicle_codes = set(fixture_vehicle_by_code)
    if vehicle_codes != all_vehicle_codes and not (
        len(vehicle_codes) == len(all_vehicle_codes) - 1
        and vehicle_codes < all_vehicle_codes
    ):
        raise ValueError(
            "Planning input must be the OSRM fixture baseline or a single-vehicle recovery"
        )
    if any(vehicle.code not in fixture_vehicle_by_code for vehicle in planning.vehicles):
        raise ValueError("Planning input contains a vehicle outside the OSRM fixture")
    excluded_codes = {vehicle.code for vehicle in planning.excluded_vehicles}
    expected_excluded = all_vehicle_codes - vehicle_codes
    if excluded_codes != expected_excluded:
        raise ValueError(
            "Planning input excluded-vehicle state does not match the OSRM fixture phase"
        )
    if len(excluded_codes) > 1:
        raise ValueError("OSRM fixture supports one simulated vehicle failure per recovery")

    for vehicle in planning.vehicles:
        fixture_vehicle = fixture_vehicle_by_code[vehicle.code]
        if (
            vehicle.spec.vehicle_id != vehicle.code
            or vehicle.spec.capacity_liters != float(fixture_vehicle["capacity_liters"])
            or vehicle.spec.max_reloads != fixture_vehicle["max_reloads"]
            or vehicle.spec.shift_limit_minutes != fixture_vehicle["shift_limit_minutes"]
            or vehicle.spec.start_depot_id != fixture_vehicle["start_depot_id"]
            or vehicle.spec.reload_depot_id != fixture_vehicle["reload_depot_id"]
            or vehicle.spec.end_depot_id != fixture_vehicle["end_depot_id"]
        ):
            raise ValueError(f"Planning vehicle {vehicle.code!r} does not match the OSRM fixture contract")
        for depot_id in (
            vehicle.spec.start_depot_id,
            vehicle.spec.reload_depot_id,
            vehicle.spec.end_depot_id,
        ):
            anchor = anchor_coordinates.get(depot_id)
            if anchor is None:
                raise ValueError(f"Unknown OSRM fixture depot node: {depot_id}")
            node_coordinates[depot_id] = NodeCoordinate(
                node_id=depot_id,
                longitude=anchor.longitude,
                latitude=anchor.latitude,
            )

    required = required_node_ids(planning)
    missing = set(required) - set(node_coordinates)
    extra = set(node_coordinates) - set(required)
    if missing or extra:
        raise ValueError(
            f"OSRM fixture coordinate mismatch; missing={sorted(missing)}, extra={sorted(extra)}"
        )

    return tuple(node_coordinates[node_id] for node_id in required)


def build_osrm_integration_weather_coordinates() -> tuple[NodeCoordinate, ...]:
    """Return each of the 13 unique published access anchors exactly once."""
    _, coordinates, _ = _load_and_validate()
    return tuple(coordinates[key] for key in sorted(coordinates))


def create_osrm_integration_recovery_snapshot(
    planning: PlanningInput,
    vehicle_code: str,
) -> PlanningInput:
    """Create a new synthetic recovery input without mutating its baseline."""
    return create_vehicle_unavailable_snapshot(planning, vehicle_code)
