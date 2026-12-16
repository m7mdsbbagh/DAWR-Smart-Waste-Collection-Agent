"""Deterministic, explicitly simulated DAWR demo scenarios.

This module creates in-memory planning inputs and synthetic directed travel
matrices. It does not read from or write to the database and does not call a
live routing provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import asin, cos, radians, sin, sqrt
from decimal import Decimal

from src.dawr_domain import NodeCoordinate, TravelCost, VehicleSpec
from src.planning_input import (
    CollectionJob,
    ExcludedVehicle,
    PlanningInput,
    PlanningVehicle,
)
from src.travel_matrix import TravelMatrix, required_node_ids


DEMO_MATRIX_SOURCE = "synthetic_vehicle_failure_demo_v1"
DEMO_FAILED_VEHICLE_CODE = "V002"
DEMO_JOB_COUNT = 18
DEMO_VEHICLE_COUNT = 3
DEMO_PICKUP_LITERS = Decimal("180")
DEMO_VEHICLE_CAPACITY_LITERS = 600.0
DEMO_MAX_RELOADS = 2
DEMO_SHIFT_LIMIT_MINUTES = 240
DEMO_AVERAGE_SPEED_KMH = 24.0
DEMO_DETOUR_FACTOR = 1.25


@dataclass(frozen=True, slots=True)
class VehicleFailureDemoScenario:
    """Baseline planning input plus the vehicle to remove in simulation."""

    planning: PlanningInput
    failed_vehicle_code: str


def build_vehicle_failure_demo_scenario() -> VehicleFailureDemoScenario:
    """Build 18 synthetic jobs around three synthetic vehicle depots.

    Six jobs are placed in each depot's local zone. Each job requests 180 L.
    Each vehicle has a 600 L capacity, at most two intermediate reloads, and
    a 240-minute shift. The values are designed for a reproducible solver
    demonstration, not calibrated to a real fleet or municipality.
    """

    vehicles = []
    for zone in range(DEMO_VEHICLE_COUNT):
        number = zone + 1
        code = f"V{number:03d}"
        depot_id = f"D{number:03d}"
        vehicles.append(
            PlanningVehicle(
                code=code,
                spec=VehicleSpec(
                    vehicle_id=code,
                    capacity_liters=DEMO_VEHICLE_CAPACITY_LITERS,
                    max_reloads=DEMO_MAX_RELOADS,
                    shift_limit_minutes=DEMO_SHIFT_LIMIT_MINUTES,
                    start_depot_id=depot_id,
                    reload_depot_id=depot_id,
                    end_depot_id=depot_id,
                ),
            )
        )

    jobs = []
    for number in range(1, DEMO_JOB_COUNT + 1):
        code = f"C{number:03d}"
        jobs.append(
            CollectionJob(
                container_id=f"SIM-{code}",
                code=code,
                node_id=f"N-{code}",
                pickup_liters=DEMO_PICKUP_LITERS,
            )
        )

    planning = PlanningInput(
        jobs=tuple(jobs),
        vehicles=tuple(vehicles),
        excluded_vehicles=(),
        decisions=(),
    )

    return VehicleFailureDemoScenario(
        planning=planning,
        failed_vehicle_code=DEMO_FAILED_VEHICLE_CODE,
    )


def create_vehicle_unavailable_snapshot(
    planning: PlanningInput,
    vehicle_code: str,
) -> PlanningInput:
    """Return a new planning input excluding one vehicle for simulation.

    The original PlanningInput is immutable and remains unchanged. This
    function never changes a database vehicle status or operational record.
    """

    matches = tuple(
        vehicle
        for vehicle in planning.vehicles
        if vehicle.code == vehicle_code
    )
    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly one available vehicle named {vehicle_code!r}"
        )

    remaining = tuple(
        vehicle
        for vehicle in planning.vehicles
        if vehicle.code != vehicle_code
    )
    if not remaining:
        raise ValueError("Simulation cannot remove the entire available fleet")

    excluded = planning.excluded_vehicles + (
        ExcludedVehicle(
            code=vehicle_code,
            reason="simulated_vehicle_failure",
        ),
    )

    return PlanningInput(
        jobs=planning.jobs,
        vehicles=remaining,
        excluded_vehicles=excluded,
        decisions=planning.decisions,
        collection_mode=planning.collection_mode,
    )


def _coordinate_catalog() -> dict[str, NodeCoordinate]:
    """Return synthetic WGS84-like coordinates; not a real pilot dataset."""

    coordinates: dict[str, NodeCoordinate] = {}
    local_offsets = (
        (-0.0015, -0.0010),
        (-0.0010, 0.0012),
        (-0.0003, -0.0015),
        (0.0005, 0.0014),
        (0.0012, -0.0007),
        (0.0017, 0.0005),
    )

    for zone in range(DEMO_VEHICLE_COUNT):
        number = zone + 1
        depot_id = f"D{number:03d}"
        center_lon = 35.0 + zone * 0.08
        center_lat = 31.0
        coordinates[depot_id] = NodeCoordinate(
            node_id=depot_id,
            longitude=center_lon,
            latitude=center_lat,
        )

        first_job_number = zone * 6 + 1
        for offset_index, (delta_lon, delta_lat) in enumerate(local_offsets):
            job_number = first_job_number + offset_index
            code = f"C{job_number:03d}"
            node_id = f"N-{code}"
            coordinates[node_id] = NodeCoordinate(
                node_id=node_id,
                longitude=center_lon + delta_lon,
                latitude=center_lat + delta_lat,
            )

    return coordinates


def _haversine_km(
    origin: NodeCoordinate,
    destination: NodeCoordinate,
) -> float:
    earth_radius_km = 6371.0088
    lat1 = radians(origin.latitude)
    lat2 = radians(destination.latitude)
    delta_lat = lat2 - lat1
    delta_lon = radians(destination.longitude - origin.longitude)
    value = (
        sin(delta_lat / 2) ** 2
        + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2
    )
    value = max(0.0, min(1.0, value))
    return 2 * earth_radius_km * asin(sqrt(value))


def build_vehicle_failure_demo_matrix(
    planning: PlanningInput,
) -> tuple[TravelMatrix, tuple[NodeCoordinate, ...]]:
    """Build a complete deterministic directed matrix for the demo input.

    Directional multipliers represent synthetic one-way/congestion effects.
    They are deliberately labelled synthetic and must not be presented as
    measured road costs or OSRM results.
    """

    catalog = _coordinate_catalog()
    node_ids = tuple(sorted(required_node_ids(planning)))
    missing = set(node_ids) - set(catalog)
    if missing:
        raise ValueError(f"Demo coordinates missing nodes: {sorted(missing)}")

    coordinates = tuple(catalog[node_id] for node_id in node_ids)
    ranks = {node_id: index for index, node_id in enumerate(node_ids)}
    by_id = {node.node_id: node for node in coordinates}
    costs: dict[tuple[str, str], TravelCost] = {}

    for origin_id in node_ids:
        for destination_id in node_ids:
            if origin_id == destination_id:
                costs[(origin_id, destination_id)] = TravelCost(0.0, 0.0)
                continue

            base_distance = (
                _haversine_km(
                    by_id[origin_id],
                    by_id[destination_id],
                )
                * DEMO_DETOUR_FACTOR
            )

            forward = ranks[origin_id] < ranks[destination_id]
            distance_factor = 1.0 if forward else 1.12
            duration_factor = 1.0 if forward else 1.08
            distance_km = base_distance * distance_factor
            duration_minutes = (
                distance_km
                / DEMO_AVERAGE_SPEED_KMH
                * 60.0
                * duration_factor
            )

            costs[(origin_id, destination_id)] = TravelCost(
                distance_km=distance_km,
                duration_minutes=duration_minutes,
            )

    matrix = TravelMatrix(
        node_ids=node_ids,
        costs=costs,
        source=DEMO_MATRIX_SOURCE,
        detour_factor=DEMO_DETOUR_FACTOR,
        average_speed_kmh=DEMO_AVERAGE_SPEED_KMH,
    )
    return matrix, coordinates
