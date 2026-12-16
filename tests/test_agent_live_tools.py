from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from src.agent_tools import AgentSession, AgentToolExecutor
from src.collection_policy import (
    CollectionDecision,
    CollectionMode,
    CollectionReason,
    ContainerObservation,
)
from src.dawr_domain import VehicleSpec
from src.planning_input import (
    CollectionJob,
    PlanningInput,
    PlanningVehicle,
)
from src.travel_matrix import NodeCoordinate


@dataclass(frozen=True)
class _Snapshot:
    captured_at: datetime
    planning: PlanningInput
    coordinates: tuple[NodeCoordinate, ...]
    isolation_level: str
    read_only: bool


def _valid_outcome(planning: PlanningInput):
    vehicle = planning.vehicles[0]
    served_ids = tuple(job.container_id for job in planning.jobs)
    total_load = sum((job.pickup_liters for job in planning.jobs), Decimal("0"))
    route = SimpleNamespace(
        vehicle_id=vehicle.spec.vehicle_id,
        vehicle_code=vehicle.code,
        served_container_ids=served_ids,
        trip_loads_liters=(total_load,),
        node_sequence=(vehicle.spec.start_depot_id, *[job.node_id for job in planning.jobs], vehicle.spec.end_depot_id),
    )
    validation_route = SimpleNamespace(
        duration_minutes=12.5,
        distance_km=3.25,
        trip_count=1,
        reload_count=0,
        max_load_liters=float(total_load),
    )
    candidate = SimpleNamespace(
        routes=(route,),
        matrix_source="offline_estimated",
    )
    validation = SimpleNamespace(
        valid=True,
        errors=(),
        routes={vehicle.spec.vehicle_id: validation_route},
    )
    return SimpleNamespace(
        valid=True,
        status="validated_plan",
        solver="exact_reference",
        optimality_proven=True,
        reasons=(),
        warnings=(),
        candidate=candidate,
        validation=validation,
    )


def _planning_service_stub(*, planner=None, snapshot=None):
    module = types.ModuleType("src.planning_service")
    if planner is not None:
        module.generate_plan = planner
        module.PlanningOutcome = SimpleNamespace
    if snapshot is not None:
        module.capture_planning_snapshot = lambda *, collection_mode: snapshot
    return module


class AgentLiveToolsTests(TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.container_id = UUID("00000000-0000-0000-0000-000000000101")
        observation = ContainerObservation(
            container_id=self.container_id,
            code="C001",
            node_id="N-C001",
            capacity_liters=Decimal("1000"),
            threshold_percent=Decimal("80"),
            status="active",
            node_active=True,
            fill_percent=Decimal("90"),
            quality_status="valid",
            source="hardware",
            measured_at=self.now,
        )
        decision = CollectionDecision(
            observation=observation,
            reason=CollectionReason.COLLECTION_REQUIRED,
            mode=CollectionMode.LIVE,
            estimated_liters=Decimal("900"),
        )
        self.job = CollectionJob(
            container_id=str(self.container_id),
            code="C001",
            node_id="N-C001",
            pickup_liters=Decimal("900"),
            source="hardware",
        )
        self.vehicle_1 = PlanningVehicle(
            code="V001",
            spec=VehicleSpec(
                vehicle_id="vehicle-1",
                capacity_liters=1000.0,
                max_reloads=1,
                shift_limit_minutes=240,
                start_depot_id="D001",
                reload_depot_id="D001",
                end_depot_id="D001",
            ),
        )
        self.vehicle_2 = PlanningVehicle(
            code="V002",
            spec=VehicleSpec(
                vehicle_id="vehicle-2",
                capacity_liters=1000.0,
                max_reloads=1,
                shift_limit_minutes=240,
                start_depot_id="D002",
                reload_depot_id="D002",
                end_depot_id="D002",
            ),
        )
        self.planning = PlanningInput(
            jobs=(self.job,),
            vehicles=(self.vehicle_1, self.vehicle_2),
            excluded_vehicles=(),
            decisions=(decision,),
            collection_mode=CollectionMode.LIVE,
        )
        self.snapshot = _Snapshot(
            captured_at=self.now,
            planning=self.planning,
            coordinates=(
                NodeCoordinate("D001", 35.0, 32.0),
                NodeCoordinate("D002", 35.1, 32.1),
                NodeCoordinate("N-C001", 35.01, 32.01),
            ),
            isolation_level="repeatable read",
            read_only=True,
        )

    def _session(self, **kwargs):
        return AgentSession.from_live_snapshot(
            self.snapshot,
            routing_mode="offline_estimated",
            **kwargs,
        )

    def _snapshot_with_sources(self, sources, *, jobs=None):
        base_decision = self.planning.decisions[0]
        decisions = []
        for index, source in enumerate(sources):
            observation = replace(
                base_decision.observation,
                container_id=UUID(int=self.container_id.int + index),
                code=f"C{index + 1:03d}",
                node_id=f"N-C{index + 1:03d}",
                source=source,
            )
            reason = (
                base_decision.reason
                if source == "hardware" and (jobs is None or jobs)
                else CollectionReason.BELOW_THRESHOLD
                if source == "hardware"
                else CollectionReason.SOURCE_NOT_ALLOWED
                if source == "simulated"
                else CollectionReason.INVALID_SOURCE
            )
            decisions.append(
                replace(
                    base_decision,
                    observation=observation,
                    reason=reason,
                )
            )
        planning = replace(
            self.planning,
            decisions=tuple(decisions),
            jobs=self.planning.jobs if jobs is None else jobs,
        )
        return replace(self.snapshot, planning=planning)

    def test_live_session_requires_explicit_routing_mode(self):
        with self.assertRaisesRegex(ValueError, "selected explicitly"):
            AgentSession.from_live_snapshot(self.snapshot, routing_mode=None)


    def test_live_osrm_requires_endpoint_only_when_routing(self):
        with patch.dict("os.environ", {}, clear=True):
            session = AgentSession.from_live_snapshot(
                self.snapshot,
                routing_mode="osrm_driving",
            )
            with self.assertRaisesRegex(ValueError, "DAWR_LIVE_OSRM_URL"):
                session.matrix_builder(session.planning)

    def test_live_osrm_rejects_public_demo_endpoint(self):
        with patch.dict(
            "os.environ",
            {"DAWR_LIVE_OSRM_URL": "https://router.project-osrm.org"},
            clear=True,
        ):
            session = AgentSession.from_live_snapshot(
                self.snapshot,
                routing_mode="osrm_driving",
            )
            with self.assertRaisesRegex(ValueError, "public project-osrm.org"):
                session.matrix_builder(session.planning)

    def test_live_status_only_does_not_require_osrm_endpoint(self):
        with patch.dict("os.environ", {}, clear=True):
            session = AgentSession.from_live_snapshot(
                self.snapshot,
                routing_mode="osrm_driving",
            )
            status = AgentToolExecutor(session).execute(
                "get_collection_status",
                {},
            )

        self.assertTrue(status.ok, status.output)
        self.assertEqual(session.routing_mode, "osrm_driving")

    def test_live_osrm_uses_dedicated_endpoint_not_generic_setting(self):
        from src.routing_provider import LIVE_OSRM_BASE_URL_ENV

        with patch.dict(
            "os.environ",
            {
                LIVE_OSRM_BASE_URL_ENV: "http://127.0.0.1:5000",
                "DAWR_OSRM_URL": "https://router.project-osrm.org",
            },
            clear=True,
        ):
            with patch(
                "src.routing_provider.build_routing_matrix",
                return_value=object(),
            ) as build_matrix:
                session = AgentSession.from_live_snapshot(
                    self.snapshot,
                    routing_mode="osrm_driving",
                )
                session.matrix_builder(session.planning)

        self.assertEqual(
            build_matrix.call_args.kwargs["osrm_base_url"],
            "http://127.0.0.1:5000",
        )
        self.assertEqual(
            build_matrix.call_args.kwargs["mode"],
            "osrm_driving",
        )

    def test_live_session_rejects_non_read_only_snapshot(self):
        with self.assertRaisesRegex(ValueError, "READ ONLY"):
            AgentSession.from_live_snapshot(
                replace(self.snapshot, read_only=False),
                routing_mode="offline_estimated",
            )

    def test_live_session_rejects_wrong_isolation_level(self):
        with self.assertRaisesRegex(ValueError, "REPEATABLE READ"):
            AgentSession.from_live_snapshot(
                replace(self.snapshot, isolation_level="read committed"),
                routing_mode="offline_estimated",
            )

    def test_live_session_rejects_non_live_collection_mode(self):
        planning = SimpleNamespace(collection_mode=CollectionMode.SIMULATION)
        with self.assertRaisesRegex(ValueError, "CollectionMode.LIVE"):
            AgentSession.from_live_snapshot(
                replace(self.snapshot, planning=planning),
                routing_mode="offline_estimated",
            )

    def test_live_session_rejects_future_snapshot_timestamp(self):
        future_snapshot = replace(
            self.snapshot,
            captured_at=self.now + timedelta(minutes=1),
        )
        with self.assertRaisesRegex(ValueError, "future"):
            AgentSession.from_live_snapshot(
                future_snapshot,
                routing_mode="offline_estimated",
            )

    def test_live_status_fails_closed_when_collection_decisions_are_missing(self):
        planning = SimpleNamespace(jobs=(), vehicles=(), excluded_vehicles=())
        session = AgentSession(
            planning=planning,
            failed_vehicle_code=None,
            matrix_builder=lambda value: (None, ()),
            plan_runner=lambda value, provider: None,
            failure_transform=lambda value, code: value,
            data_provenance="database_hardware_labeled",
            collection_mode="live",
            simulation=False,
            snapshot_captured_at=self.now,
            routing_mode="offline_estimated",
            source_counts={"hardware": 1},
        )

        result = AgentToolExecutor(session).execute("get_collection_status", {})

        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "precondition_failed")
        self.assertIn("missing collection decisions", result.output["message"])

    def test_live_status_discloses_source_label_limit_and_no_authority(self):
        executor = AgentToolExecutor(self._session())
        result = executor.execute("get_collection_status", {})

        self.assertTrue(result.ok, result.output)
        self.assertEqual(result.output["collection_mode"], "live")
        self.assertEqual(result.output["data_provenance"], "database_hardware_labeled")
        self.assertEqual(result.output["source_trust"], "database_source_label_only; sensor identity is not independently attested")
        self.assertEqual(result.output["source_counts"], {"hardware": 1})
        self.assertFalse(result.output["simulation"])
        self.assertFalse(result.output["execution_authorized"])
        self.assertEqual(result.output["plan_persistence"], "in_memory_session_only")
        self.assertEqual(result.output["jobs"][0]["source"], "hardware")

    def test_live_simulated_only_sources_are_marked_as_simulation(self):
        snapshot = self._snapshot_with_sources(("simulated",), jobs=())
        session = AgentSession.from_live_snapshot(
            snapshot,
            routing_mode="offline_estimated",
        )
        executor = AgentToolExecutor(session)

        status = executor.execute("get_collection_status", {})

        self.assertTrue(status.ok, status.output)
        self.assertEqual(status.output["data_provenance"], "database_simulated")
        self.assertEqual(status.output["source_counts"], {"simulated": 1})
        self.assertTrue(status.output["simulation"])
        self.assertEqual(status.output["planning_readiness"], "blocked_by_data_provenance")
        self.assertEqual(status.output["provenance_excluded_count"], 1)

        session.plan_runner = lambda planning, matrix_provider: SimpleNamespace(
            valid=False,
            status="blocked_by_data_provenance",
            solver=None,
            reasons=("No LIVE-eligible collection jobs remain.",),
            warnings=(),
        )
        preview = executor.execute("preview_collection_plan", {})
        self.assertTrue(preview.ok, preview.output)
        self.assertEqual(preview.output["status"], "blocked_by_data_provenance")

    def test_live_mixed_snapshot_tracks_rejected_sources_separately_from_plan_jobs(self):
        snapshot = self._snapshot_with_sources(("hardware", "simulated"))
        session = AgentSession.from_live_snapshot(
            snapshot,
            routing_mode="offline_estimated",
        )
        result = AgentToolExecutor(session).execute("get_collection_status", {})

        self.assertTrue(result.ok, result.output)
        self.assertEqual(result.output["data_provenance"], "database_mixed_sources")
        self.assertEqual(
            result.output["source_counts"],
            {"hardware": 1, "simulated": 1},
        )
        # The simulated observation is rejected by LIVE policy; only the
        # hardware-labelled eligible job enters the plan.
        self.assertFalse(result.output["simulation"])
        self.assertEqual(result.output["eligible_job_source_counts"], {"hardware": 1})
        self.assertEqual(result.output["planning_readiness"], "ready_with_provenance_exclusions")

    def test_live_missing_source_evidence_fails_closed(self):
        snapshot = self._snapshot_with_sources((), jobs=())
        session = AgentSession.from_live_snapshot(
            snapshot,
            routing_mode="offline_estimated",
        )
        result = AgentToolExecutor(session).execute("get_collection_status", {})

        self.assertTrue(result.ok, result.output)
        self.assertEqual(result.output["data_provenance"], "database_no_source_evidence")
        self.assertEqual(result.output["source_counts"], {})
        self.assertTrue(result.output["simulation"])
        self.assertEqual(result.output["planning_readiness"], "no_collection_required")

    def test_live_unrecognized_source_fails_closed(self):
        snapshot = self._snapshot_with_sources(("Hardware",), jobs=())
        session = AgentSession.from_live_snapshot(
            snapshot,
            routing_mode="offline_estimated",
        )
        result = AgentToolExecutor(session).execute("get_collection_status", {})

        self.assertTrue(result.ok, result.output)
        self.assertEqual(result.output["data_provenance"], "database_unverified_sources")
        self.assertEqual(result.output["source_counts"], {"Hardware": 1})
        self.assertTrue(result.output["simulation"])
        self.assertEqual(result.output["planning_readiness"], "blocked_by_data_provenance")

    def test_live_hardware_snapshot_without_eligible_jobs_reports_no_collection_required(self):
        snapshot = self._snapshot_with_sources(("hardware",), jobs=())
        session = AgentSession.from_live_snapshot(
            snapshot,
            routing_mode="offline_estimated",
        )
        planner_calls = []
        matrix_calls = []

        def no_job_outcome(planning, matrix_provider):
            planner_calls.append(planning)
            return SimpleNamespace(
                valid=False,
                status="no_collection_required",
                solver=None,
                reasons=(),
                warnings=(),
            )

        session.plan_runner = no_job_outcome
        session.matrix_builder = lambda planning: matrix_calls.append(planning)
        executor = AgentToolExecutor(session)

        status = executor.execute("get_collection_status", {})
        preview = executor.execute("preview_collection_plan", {})

        self.assertTrue(status.ok, status.output)
        self.assertEqual(status.output["planning_readiness"], "no_collection_required")
        self.assertFalse(status.output["simulation"])
        self.assertTrue(preview.ok, preview.output)
        self.assertEqual(preview.output["status"], "no_collection_required")
        self.assertEqual(planner_calls, [session.planning])
        self.assertEqual(matrix_calls, [])
        self.assertEqual(session.plans, {})

    def test_live_preview_uses_captured_snapshot_and_stays_non_operational(self):
        session = self._session()
        executor = AgentToolExecutor(session)
        planner = lambda planning, matrix_provider, solver_runtime_seconds: _valid_outcome(planning)
        module = _planning_service_stub(planner=planner)
        with patch.dict(sys.modules, {"src.planning_service": module}):
            with patch.object(module, "generate_plan", wraps=planner) as plan:
                result = executor.execute("preview_collection_plan", {})

        self.assertTrue(result.ok, result.output)
        self.assertTrue(result.output["valid"])
        self.assertEqual(result.output["data_provenance"], "database_hardware_labeled")
        self.assertEqual(result.output["collection_mode"], "live")
        self.assertFalse(result.output["simulation"])
        self.assertFalse(result.output["execution_authorized"])
        self.assertEqual(result.output["matrix_source"], "offline_estimated")
        plan.assert_called_once()
        self.assertEqual(plan.call_args.kwargs["solver_runtime_seconds"], 10.0)
        matrix_provider = plan.call_args.kwargs["matrix_provider"]
        matrix, coordinates = matrix_provider(session.planning)
        self.assertEqual(matrix.source, "offline_estimated")
        self.assertEqual({node.node_id for node in coordinates}, {"D001", "D002", "N-C001"})

    def test_live_failure_simulation_filters_removed_vehicle_coordinates(self):
        session = self._session()
        executor = AgentToolExecutor(session)
        seen = []

        def planner(planning, matrix_provider, solver_runtime_seconds):
            matrix, coordinates = matrix_provider(planning)
            seen.append((planning, coordinates, matrix.source, solver_runtime_seconds))
            return _valid_outcome(planning)

        module = _planning_service_stub(planner=planner)
        with patch.dict(sys.modules, {"src.planning_service": module}):
            baseline = executor.execute("preview_collection_plan", {})
            recovery = executor.execute(
                "simulate_vehicle_failure",
                {"vehicle_code": "V002"},
            )

        self.assertTrue(baseline.ok, baseline.output)
        self.assertTrue(recovery.ok, recovery.output)
        self.assertTrue(recovery.output["simulation"])
        self.assertFalse(recovery.output["execution_authorized"])
        self.assertEqual(len(session.planning.vehicles), 2)
        self.assertEqual(len(seen[1][0].vehicles), 1)
        self.assertEqual(
            {node.node_id for node in seen[1][1]},
            {"D001", "N-C001"},
        )
        self.assertEqual(seen[1][2], "offline_estimated")
        self.assertEqual(seen[1][3], 10.0)

    def test_live_plan_comparison_requires_same_snapshot_and_marks_simulation(self):
        executor = AgentToolExecutor(self._session())
        planner = lambda planning, matrix_provider, solver_runtime_seconds: _valid_outcome(planning)
        module = _planning_service_stub(planner=planner)
        with patch.dict(sys.modules, {"src.planning_service": module}):
            baseline = executor.execute("preview_collection_plan", {})
            recovery = executor.execute(
                "simulate_vehicle_failure",
                {"vehicle_code": "V002"},
            )
        comparison = executor.execute(
            "compare_plan_scenarios",
            {
                "baseline_plan_id": baseline.output["plan_id"],
                "recovery_plan_id": recovery.output["plan_id"],
            },
        )
        self.assertTrue(comparison.ok, comparison.output)
        self.assertEqual(comparison.output["data_provenance"], "database_hardware_labeled")
        self.assertTrue(comparison.output["simulation"])
        self.assertFalse(comparison.output["execution_authorized"])

    def test_stale_snapshot_is_rejected_before_status_and_planning(self):
        session = self._session(max_snapshot_age_seconds=60)
        session.snapshot_captured_at = self.now - timedelta(minutes=3)
        executor = AgentToolExecutor(session)

        status = executor.execute("get_collection_status", {})
        plan = executor.execute("preview_collection_plan", {})

        self.assertFalse(status.ok)
        self.assertEqual(status.error_code, "precondition_failed")
        self.assertFalse(plan.ok)
        self.assertEqual(plan.error_code, "precondition_failed")

    def test_snapshot_expiring_during_planning_rejects_the_result(self):
        session = self._session()
        executor = AgentToolExecutor(session)
        planner = lambda planning, matrix_provider, solver_runtime_seconds: _valid_outcome(planning)
        module = _planning_service_stub(planner=planner)
        with patch.dict(sys.modules, {"src.planning_service": module}):
            with patch.object(
                AgentSession,
                "ensure_snapshot_fresh",
                side_effect=[0.0, ValueError("Planning snapshot is stale")],
            ):
                result = executor.execute("preview_collection_plan", {})

        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "precondition_failed")
        self.assertEqual(session.plans, {})

    def test_live_database_factory_forces_live_mode(self):
        captured_modes = []
        module = types.ModuleType("src.planning_service")

        def capture(*, collection_mode):
            captured_modes.append(collection_mode)
            return self.snapshot

        module.capture_planning_snapshot = capture
        with patch.dict(sys.modules, {"src.planning_service": module}):
            session = AgentSession.from_live_database(
                routing_mode="offline_estimated",
            )
        self.assertEqual(captured_modes, [CollectionMode.LIVE])
        self.assertEqual(session.collection_mode, "live")
        self.assertEqual(session.collection_mode, "live")

    def test_live_tool_descriptions_disclose_read_only_boundary(self):
        definitions = {
            item.name: item.as_dict()
            for item in AgentToolExecutor(self._session()).definitions
        }
        self.assertIn("read-only PostgreSQL", definitions["get_collection_status"]["description"])
        self.assertIn("not persisted, approved, or activated", definitions["preview_collection_plan"]["description"])
