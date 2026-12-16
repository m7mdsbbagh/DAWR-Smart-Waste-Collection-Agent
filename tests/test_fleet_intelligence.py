from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import ModuleType
from unittest import TestCase
from unittest.mock import patch
import sys

from src.fleet_intelligence import build_fleet_snapshot, capture_fleet_snapshot


class FleetIntelligenceTests(TestCase):
    def setUp(self):
        self.captured_at = datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc)

    @staticmethod
    def row(
        code: str,
        *,
        status: str = "available",
        capacity: str | None = "1200.00",
        max_reloads=2,
        shift_limit=480,
        start_active: bool = True,
        reload_active: bool = True,
        end_active: bool = True,
    ):
        return {
            "code": code,
            "operational_status": status,
            "capacity_liters": capacity,
            "max_reloads": max_reloads,
            "shift_limit_minutes": shift_limit,
            "start_depot_node_id": "DEPOT-START",
            "reload_depot_node_id": "DEPOT-RELOAD",
            "end_depot_node_id": "DEPOT-END",
            "start_depot_active": start_active,
            "reload_depot_active": reload_active,
            "end_depot_active": end_active,
        }

    def snapshot(self, rows):
        return build_fleet_snapshot(
            rows,
            captured_at=self.captured_at,
            isolation_level="repeatable read",
            read_only=True,
        )

    def test_eligible_and_excluded_vehicles_share_one_summary(self):
        snapshot = self.snapshot((
            self.row("V001"),
            self.row("V002", status="maintenance"),
            self.row("V003", reload_active=False),
        ))

        self.assertEqual(snapshot.summary.total_vehicles, 3)
        self.assertEqual(snapshot.summary.eligible_vehicles, 1)
        self.assertEqual(snapshot.summary.excluded_vehicles, 2)
        self.assertEqual(snapshot.summary.registered_capacity_liters, Decimal("3600.00"))
        self.assertEqual(snapshot.summary.eligible_one_trip_capacity_liters, Decimal("1200.00"))
        self.assertTrue(snapshot.summary.capacity_data_complete)
        self.assertTrue(snapshot.vehicles[0].eligible_for_planning)
        self.assertEqual(snapshot.vehicles[1].exclusion_reason, "vehicle_maintenance")
        self.assertEqual(snapshot.vehicles[2].exclusion_reason, "reload_depot_inactive")

    def test_invalid_capacity_is_not_silently_included_in_registered_total(self):
        snapshot = self.snapshot((
            self.row("V001"),
            self.row("V002", capacity="NaN"),
        ))

        self.assertFalse(snapshot.summary.capacity_data_complete)
        self.assertIsNone(snapshot.summary.registered_capacity_liters)
        self.assertEqual(snapshot.summary.eligible_one_trip_capacity_liters, Decimal("1200.00"))
        self.assertEqual(snapshot.vehicles[1].capacity_liters, None)
        self.assertEqual(snapshot.vehicles[1].exclusion_reason, "invalid_capacity")

    def test_nonpositive_capacity_is_not_counted_as_complete(self):
        snapshot = self.snapshot((self.row("V001", capacity="0"),))
        self.assertFalse(snapshot.summary.capacity_data_complete)
        self.assertIsNone(snapshot.summary.registered_capacity_liters)
        self.assertEqual(snapshot.vehicles[0].exclusion_reason, "invalid_capacity")

    def test_invalid_operational_limits_fail_closed(self):
        snapshot = self.snapshot((
            self.row("V001", max_reloads=1.5),
            self.row("V002", shift_limit=0),
        ))

        self.assertEqual(snapshot.summary.eligible_vehicles, 0)
        self.assertEqual(
            [item.exclusion_reason for item in snapshot.vehicles],
            ["invalid_operational_limits", "invalid_operational_limits"],
        )

    def test_unknown_status_is_reported_as_invalid(self):
        snapshot = self.snapshot((self.row("V001", status="ready"),))
        self.assertEqual(snapshot.vehicles[0].operational_status, "unknown")
        self.assertEqual(snapshot.vehicles[0].exclusion_reason, "invalid_status")
        self.assertFalse(snapshot.vehicles[0].eligible_for_planning)

    def test_empty_fleet_has_zero_totals(self):
        snapshot = self.snapshot(())
        self.assertEqual(snapshot.summary.total_vehicles, 0)
        self.assertEqual(snapshot.summary.eligible_vehicles, 0)
        self.assertEqual(snapshot.summary.excluded_vehicles, 0)
        self.assertEqual(snapshot.summary.registered_capacity_liters, Decimal("0"))
        self.assertEqual(snapshot.summary.eligible_one_trip_capacity_liters, Decimal("0"))

    def test_snapshot_requires_repeatable_read_and_read_only(self):
        with self.assertRaisesRegex(RuntimeError, "REPEATABLE READ"):
            build_fleet_snapshot(
                (),
                captured_at=self.captured_at,
                isolation_level="read committed",
                read_only=True,
            )
        with self.assertRaisesRegex(RuntimeError, "READ ONLY"):
            build_fleet_snapshot(
                (),
                captured_at=self.captured_at,
                isolation_level="repeatable read",
                read_only=False,
            )

    def test_snapshot_requires_timezone_aware_timestamp(self):
        with self.assertRaisesRegex(RuntimeError, "timezone-aware"):
            build_fleet_snapshot(
                (),
                captured_at=datetime(2026, 12, 7, 10, 30),
                isolation_level="repeatable read",
                read_only=True,
            )

    def test_database_capture_uses_read_only_repeatable_read_transaction(self):
        from sqlalchemy import MetaData, Table, Column, String, Integer, Numeric, Boolean

        metadata = MetaData()
        Table(
            "vehicles", metadata,
            Column("code", String), Column("status", String),
            Column("capacity_liters", Numeric), Column("max_reloads", Integer),
            Column("shift_limit_minutes", Integer),
            Column("start_depot_node_id", String),
            Column("reload_depot_node_id", String),
            Column("end_depot_node_id", String), schema="dawr",
        )
        Table(
            "routing_nodes", metadata,
            Column("node_id", String), Column("is_active", Boolean), schema="dawr",
        )

        row = self.row("V001")
        captured_sql = []

        class Result:
            def one(self):
                return (self_outer.captured_at, "repeatable read", "on")

            def mappings(self):
                return self

            def all(self):
                return [row]

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execution_options(self, **kwargs):
                self_outer.isolation = kwargs.get("isolation_level")
                return self

            def begin(self):
                from contextlib import nullcontext
                return nullcontext(self)

            def exec_driver_sql(self, statement):
                captured_sql.append(statement)
                return Result()

            def execute(self, statement):
                self_outer.statement = statement
                return Result()

        class Engine:
            def connect(self):
                return Connection()

        class Metadata:
            tables = metadata.tables

        database_module = ModuleType("src.database")
        database_module.DB_SCHEMA = "dawr"
        database_module.engine = Engine()
        models_module = ModuleType("src.models")
        models_module.Base = type("Base", (), {"metadata": Metadata()})
        self_outer = self

        with patch.dict(sys.modules, {
            "src.database": database_module,
            "src.models": models_module,
        }):
            snapshot = capture_fleet_snapshot()

        self.assertEqual(self.isolation, "REPEATABLE READ")
        self.assertIn("SET TRANSACTION READ ONLY", captured_sql)
        self.assertIn("transaction_read_only", captured_sql[1])
        self.assertEqual(snapshot.summary.eligible_vehicles, 1)
        self.assertTrue(snapshot.read_only)
