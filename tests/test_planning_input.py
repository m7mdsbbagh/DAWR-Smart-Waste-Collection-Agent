
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID
from unittest import TestCase

from src.dawr_domain import VehicleSpec
from src.planning_input import (
    CollectionJob,
    PlanningInput,
    PlanningVehicle,
    build_collection_jobs,
    screen_capacity,
    vehicle_exclusion_reason,
)
from src.collection_policy import (
    CollectionMode,
    ContainerObservation,
    evaluate_collection,
)


class PlanningInputTests(TestCase):

    def make_job(self, code, volume):

        return CollectionJob(
            container_id=code,
            code=code,
            node_id=f"NODE-{code}",
            pickup_liters=Decimal(str(volume)),
        )

    def make_vehicle(self, capacity=600, reloads=1):

        return PlanningVehicle(
            code="V001",
            spec=VehicleSpec(
                vehicle_id="V001",
                capacity_liters=capacity,
                max_reloads=reloads,
                shift_limit_minutes=480,
                start_depot_id="D001",
                reload_depot_id="D001",
                end_depot_id="D001",
            ),
        )

    def test_demo_capacity_screen(self):

        jobs = tuple(
            self.make_job(code, volume)
            for code, volume in (
                ("C001", 270),
                ("C002", 240),
                ("C003", 280),
                ("C004", 210),
            )
        )

        result = screen_capacity(
            jobs,
            (self.make_vehicle(),),
        )

        self.assertTrue(result.ready)

        self.assertEqual(
            result.total_demand_liters,
            Decimal("1000"),
        )

        self.assertEqual(
            result.theoretical_capacity_liters,
            Decimal("1200"),
        )

    def test_insufficient_capacity(self):

        result = screen_capacity(
            (
                self.make_job("C001", 400),
                self.make_job("C002", 400),
            ),
            (self.make_vehicle(reloads=0),),
        )

        self.assertFalse(result.ready)

        self.assertIn(
            "insufficient_total_collection_capacity",
            result.blockers,
        )

    def test_oversized_container(self):

        result = screen_capacity(
            (self.make_job("C001", 700),),
            (self.make_vehicle(),),
        )

        self.assertFalse(result.ready)

        self.assertIn(
            "container_exceeds_vehicle_capacity:C001",
            result.blockers,
        )

    def test_no_available_vehicles(self):

        result = screen_capacity(
            (self.make_job("C001", 200),),
            (),
        )

        self.assertIn(
            "no_available_vehicles",
            result.blockers,
        )

    def test_no_collection_required(self):

        result = screen_capacity(
            (),
            (self.make_vehicle(),),
        )

        self.assertEqual(
            result.status,
            "no_collection_required",
        )

        self.assertFalse(result.ready)

    def test_capacity_screen_is_not_route_proof(self):

        # 1050 L fits theoretical capacity of 1200 L,
        # but three 350 L jobs cannot fit into two
        # indivisible 600 L trips.

        jobs = tuple(
            self.make_job(f"C00{i}", 350)
            for i in range(1, 4)
        )

        result = screen_capacity(
            jobs,
            (self.make_vehicle(),),
        )

        self.assertTrue(result.ready)

    def vehicle_reason(self, **changes):

        values = {
            "status": "available",
            "capacity": Decimal("600"),
            "max_reloads": 1,
            "shift_limit_minutes": 480,
            "start_active": True,
            "reload_active": True,
            "end_active": True,
        }

        values.update(changes)

        return vehicle_exclusion_reason(**values)

    def test_available_vehicle(self):

        self.assertIsNone(self.vehicle_reason())

    def test_vehicle_under_maintenance(self):

        self.assertEqual(
            self.vehicle_reason(status="maintenance"),
            "vehicle_maintenance",
        )

    def test_inactive_depots(self):

        for field, reason in (
            ("start_active", "start_depot_inactive"),
            ("reload_active", "reload_depot_inactive"),
            ("end_active", "end_depot_inactive"),
        ):

            with self.subTest(field=field):

                self.assertEqual(
                    self.vehicle_reason(**{field: False}),
                    reason,
                )

    def test_invalid_vehicle_capacity(self):

        for capacity in ("0", "-1", "NaN", "Infinity"):

            with self.subTest(capacity=capacity):

                self.assertEqual(
                    self.vehicle_reason(
                        capacity=Decimal(capacity)
                    ),
                    "invalid_capacity",
                )

    def test_planning_input_rejects_non_integer_reload_limits(self):
        for invalid_value in (1.5, 1.0, True, "1"):
            with self.subTest(value=invalid_value):
                vehicle = self.make_vehicle(reloads=invalid_value)
                with self.assertRaisesRegex(ValueError, "max_reloads"):
                    PlanningInput(
                        jobs=(),
                        vehicles=(vehicle,),
                        excluded_vehicles=(),
                        decisions=(),
                    )

    def test_invalid_operational_limits(self):

        self.assertEqual(
            self.vehicle_reason(max_reloads=-1),
            "invalid_operational_limits",
        )
        self.assertEqual(
            self.vehicle_reason(max_reloads=1.5),
            "invalid_operational_limits",
        )
        self.assertEqual(
            self.vehicle_reason(max_reloads=True),
            "invalid_operational_limits",
        )

        self.assertEqual(
            self.vehicle_reason(shift_limit_minutes=0),
            "invalid_operational_limits",
        )

    def make_decision(self, source, mode):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        observation = ContainerObservation(
            container_id=UUID(int=1),
            code="C-SOURCE",
            node_id="N-SOURCE",
            capacity_liters=Decimal("500"),
            threshold_percent=Decimal("80"),
            status="active",
            node_active=True,
            fill_percent=Decimal("90"),
            quality_status="valid",
            source=source,
            measured_at=now,
        )
        return evaluate_collection(observation, now=now, mode=mode)

    def test_build_collection_jobs_preserves_reading_source(self):
        decision = self.make_decision("hardware", CollectionMode.LIVE)
        jobs = build_collection_jobs(
            (decision,),
            collection_mode=CollectionMode.LIVE,
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].source, "hardware")

    def test_build_collection_jobs_rejects_mode_mismatch(self):
        decision = self.make_decision("hardware", CollectionMode.LIVE)
        with self.assertRaisesRegex(ValueError, "mode"):
            build_collection_jobs(
                (decision,),
                collection_mode=CollectionMode.SIMULATION,
            )

    def test_planning_input_rejects_disallowed_job_source(self):
        job = CollectionJob(
            container_id="C-HW",
            code="C-HW",
            node_id="N-HW",
            pickup_liters=Decimal("100"),
            source="hardware",
        )
        with self.assertRaisesRegex(ValueError, "not allowed"):
            PlanningInput(
                jobs=(job,),
                vehicles=(),
                excluded_vehicles=(),
                decisions=(),
                collection_mode=CollectionMode.SIMULATION,
            )

    def test_planning_input_accepts_hardware_job_only_in_live_mode(self):
        decision = self.make_decision("hardware", CollectionMode.LIVE)
        job = CollectionJob(
            container_id=str(decision.observation.container_id),
            code="C-HW",
            node_id="N-SOURCE",
            pickup_liters=Decimal("450"),
            source="hardware",
        )
        planning = PlanningInput(
            jobs=(job,),
            vehicles=(),
            excluded_vehicles=(),
            decisions=(decision,),
            collection_mode="live",
        )
        self.assertEqual(planning.collection_mode, CollectionMode.LIVE)

