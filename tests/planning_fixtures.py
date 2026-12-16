from decimal import Decimal

from src.dawr_domain import VehicleSpec, TravelCost
from src.planning_input import (
    CollectionJob,
    PlanningInput,
    PlanningVehicle,
)
from src.travel_matrix import TravelMatrix


def make_exact_reference_fixture():
    vehicle = PlanningVehicle(
        code="V001",
        spec=VehicleSpec(
            vehicle_id="V001",
            capacity_liters=600,
            max_reloads=1,
            shift_limit_minutes=480,
            start_depot_id="D",
            reload_depot_id="D",
            end_depot_id="D",
        ),
    )

    planning = PlanningInput(
        jobs=(
            CollectionJob(
                "C001", "C001", "A", Decimal("400")
            ),
            CollectionJob(
                "C002", "C002", "B", Decimal("300")
            ),
        ),
        vehicles=(vehicle,),
        excluded_vehicles=(),
        decisions=(),
    )

    nodes = ("D", "A", "B")
    matrix = TravelMatrix(
        node_ids=nodes,
        costs={
            (origin, destination): TravelCost(
                distance_km=0 if origin == destination else 1,
                duration_minutes=0 if origin == destination else 2,
            )
            for origin in nodes
            for destination in nodes
        },
        source="offline_estimated",
        detour_factor=1,
        average_speed_kmh=30,
    )

    return planning, matrix, vehicle
