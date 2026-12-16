"""Solver-neutral planning result contracts.

Keeping these value objects outside the PyVRP adapter lets the exact reference
solver and independent validator import the planning contract without loading
an optimization-engine dependency.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from decimal import Decimal

from src.duration_policy import SECONDS_PER_MINUTE


@dataclass(frozen=True, slots=True)
class CandidateRoute:
    vehicle_id: str
    vehicle_code: str
    node_sequence: tuple[str, ...]
    trip_loads_liters: tuple[Decimal, ...]
    served_container_ids: tuple[str, ...]
    distance_km: float
    # Durations produced by DAWR are canonical integer seconds represented in
    # minutes for compatibility with the existing public result contract.
    duration_minutes: float

    @property
    def duration_seconds(self) -> int:
        """Recover the canonical integer seconds used to construct this route."""
        seconds = self.duration_minutes * SECONDS_PER_MINUTE
        if not isfinite(seconds):
            raise ValueError("Route duration is not representable in seconds")
        return int(round(seconds))


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    status: str
    routes: tuple[CandidateRoute, ...]
    matrix_source: str
    message: str = ""

    @property
    def total_distance_km(self) -> float:
        return sum(route.distance_km for route in self.routes)

    @property
    def total_duration_minutes(self) -> float:
        return sum(route.duration_minutes for route in self.routes)

    @property
    def total_duration_seconds(self) -> int:
        return sum(route.duration_seconds for route in self.routes)
