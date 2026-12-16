from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from src.agent_tools import AgentSession, AgentToolExecutor
from src.plan_draft_store import PlanDraftStore


@dataclass(frozen=True)
class FakeJob:
    container_id: str
    code: str
    node_id: str
    pickup_liters: Decimal


@dataclass(frozen=True)
class FakeVehicleSpec:
    capacity_liters: float = 600.0
    max_reloads: int = 2
    shift_limit_minutes: int = 240
    vehicle_id: str = "vehicle-1"
    start_depot_id: str = "D001"
    reload_depot_id: str = "D001"
    end_depot_id: str = "D001"


@dataclass(frozen=True)
class FakeVehicle:
    code: str
    spec: FakeVehicleSpec = FakeVehicleSpec()


@dataclass(frozen=True)
class FakePlanning:
    jobs: tuple[FakeJob, ...]
    vehicles: tuple[FakeVehicle, ...]
    excluded_vehicles: tuple = ()


class FakeOutcome:
    def __init__(self, planning: FakePlanning, recovery: bool):
        self.valid = True
        self.status = "validated_plan"
        self.solver = "pyvrp"
        self.optimality_proven = False
        self.reasons = ()

        if recovery:
            route_specs = (
                ("V001", "vehicle-1", ("SIM-C001", "SIM-C002", "SIM-C003"), 18.0, 2.5),
                ("V003", "vehicle-3", ("SIM-C004",), 17.0, 2.2),
            )
        else:
            route_specs = (
                ("V001", "vehicle-1", ("SIM-C001", "SIM-C002"), 10.0, 1.0),
                ("V002", "vehicle-2", ("SIM-C003",), 12.0, 2.0),
                ("V003", "vehicle-3", ("SIM-C004",), 9.0, 1.5),
            )

        routes = []
        validation_routes = {}
        for code, vehicle_id, containers, duration, distance in route_specs:
            routes.append(SimpleNamespace(
                vehicle_id=vehicle_id,
                vehicle_code=code,
                served_container_ids=containers,
                trip_loads_liters=(Decimal("360"),),
                node_sequence=("D001", "N-C001", "D001"),
            ))
            validation_routes[vehicle_id] = SimpleNamespace(
                trip_count=1,
                reload_count=0,
                duration_minutes=duration,
                distance_km=distance,
                max_load_liters=360.0,
            )

        self.candidate = SimpleNamespace(
            routes=tuple(routes),
            matrix_source="synthetic_test_matrix",
        )
        self.validation = SimpleNamespace(
            valid=True,
            errors=(),
            routes=validation_routes,
        )


class AgentToolExecutorTests(TestCase):
    def setUp(self):
        self.planning = FakePlanning(
            jobs=tuple(
                FakeJob(f"SIM-C{i:03d}", f"C{i:03d}", f"N-C{i:03d}", Decimal("180"))
                for i in range(1, 5)
            ),
            vehicles=tuple(FakeVehicle(f"V{i:03d}") for i in range(1, 4)),
        )

        def transform(planning, vehicle_code):
            remaining = tuple(v for v in planning.vehicles if v.code != vehicle_code)
            if len(remaining) == len(planning.vehicles):
                raise ValueError("Unknown vehicle")
            return FakePlanning(planning.jobs, remaining, planning.excluded_vehicles)

        def runner(planning, _matrix_builder):
            return FakeOutcome(planning, recovery=len(planning.vehicles) == 2)

        self.session = AgentSession(
            planning=self.planning,
            failed_vehicle_code="V002",
            matrix_builder=lambda planning: (None, ()),
            plan_runner=runner,
            failure_transform=transform,
        )
        self.executor = AgentToolExecutor(self.session)

    def test_plan_artifact_retains_the_exact_matrix_for_post_run_visualization(self):
        from src.dawr_domain import NodeCoordinate

        matrix = object()
        coordinates = (NodeCoordinate("D001", 35.0, 31.0),)
        self.session.matrix_builder = lambda _planning: (matrix, coordinates)
        self.session.plan_runner = lambda planning, matrix_builder: (
            matrix_builder(planning),
            FakeOutcome(planning, recovery=False),
        )[1]

        result = self.executor.execute("preview_collection_plan", {})
        self.assertTrue(result.ok, result.output)
        artifact = self.session.plans[result.output["plan_id"]]
        self.assertIs(artifact.routing_matrix, matrix)
        self.assertEqual(artifact.routing_coordinates, coordinates)

    def test_only_four_allowlisted_read_only_tools_are_exposed(self):
        self.assertEqual(
            self.executor.tool_names,
            frozenset({
                "get_collection_status",
                "preview_collection_plan",
                "simulate_vehicle_failure",
                "compare_plan_scenarios",
            }),
        )
        self.assertNotIn("approve_plan", self.executor.tool_names)
        self.assertNotIn("activate_plan", self.executor.tool_names)

    def test_weather_tool_is_injected_only_for_synthetic_demo_sessions(self):
        self.assertNotIn("get_operational_weather", self.executor.tool_names)
        calls = []

        def weather_fetcher(latitude, longitude):
            calls.append((latitude, longitude))
            return {
                "provider": "Open-Meteo Forecast API",
                "location_scope": "synthetic_scenario_centroid",
                "current": {"temperature_c": 20.0},
            }

        executor = AgentToolExecutor(self.session, weather_fetcher=weather_fetcher)
        self.assertIn("get_operational_weather", executor.tool_names)
        result = executor.execute("get_operational_weather", {})
        self.assertTrue(result.ok, result.output)
        self.assertEqual(result.output["provider"], "Open-Meteo Forecast API")
        self.assertEqual(len(calls), 1)
        self.assertAlmostEqual(calls[0][0], 31.0, places=3)
        self.assertGreater(calls[0][1], 34.9)
        self.assertLess(calls[0][1], 35.1)

    def test_weather_success_is_cached_for_the_current_agent_session(self):
        calls = []

        def weather_fetcher(latitude, longitude):
            calls.append((latitude, longitude))
            return {
                "provider": "Open-Meteo Forecast API",
                "location_scope": "synthetic_scenario_centroid",
                "current": {"temperature_c": 20.0},
            }

        executor = AgentToolExecutor(self.session, weather_fetcher=weather_fetcher)
        first = executor.execute("get_operational_weather", {})
        second = executor.execute("get_operational_weather", {})
        self.assertTrue(first.ok)
        self.assertTrue(second.ok)
        self.assertEqual(len(calls), 1)
        self.assertEqual(first.output, second.output)

    def test_weather_failure_is_a_failed_external_tool_not_a_success(self):
        def unavailable(_latitude, _longitude):
            raise RuntimeError("network unavailable")

        executor = AgentToolExecutor(self.session, weather_fetcher=unavailable)
        result = executor.execute("get_operational_weather", {})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "external_service_unavailable")
        self.assertEqual(self.session.audit[-1].status, "failed")

    def test_weather_tool_is_not_exposed_to_non_synthetic_sessions(self):
        live_session = AgentSession(
            planning=self.planning,
            failed_vehicle_code="V002",
            matrix_builder=lambda planning: (None, ()),
            plan_runner=lambda planning, matrix_builder: None,
            failure_transform=lambda planning, vehicle_code: planning,
            data_provenance="database_hardware_labeled",
            collection_mode="live",
            simulation=False,
        )
        executor = AgentToolExecutor(
            live_session,
            weather_fetcher=lambda latitude, longitude: {},
        )
        self.assertNotIn("get_operational_weather", executor.tool_names)

    def test_collection_status_marks_fixture_as_synthetic(self):
        result = self.executor.execute("get_collection_status", {})
        self.assertTrue(result.ok)
        self.assertTrue(result.output["simulation"])
        self.assertEqual(result.output["data_provenance"], "synthetic")
        self.assertEqual(result.output["job_count"], 4)
        self.assertEqual(result.output["total_demand_liters"], "720")

    def test_unknown_tool_is_rejected(self):
        result = self.executor.execute("run_shell", {})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_tool")

    def test_invalid_json_is_rejected(self):
        result = self.executor.execute("get_collection_status", "{")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_arguments")

    def test_extra_arguments_are_rejected(self):
        result = self.executor.execute(
            "get_collection_status",
            {"sql": "SELECT 1"},
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_arguments")

    def test_failure_simulation_requires_validated_baseline(self):
        result = self.executor.execute(
            "simulate_vehicle_failure",
            {"vehicle_code": "V002"},
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "precondition_failed")

    def test_failure_simulation_does_not_mutate_original_planning_input(self):
        baseline = self.executor.execute("preview_collection_plan", {})
        self.assertTrue(baseline.ok)
        recovery = self.executor.execute(
            "simulate_vehicle_failure",
            {"vehicle_code": "V002"},
        )
        self.assertTrue(recovery.ok)
        self.assertEqual(len(self.session.planning.vehicles), 3)
        self.assertEqual(len(self.session.plans[recovery.output["plan_id"]].planning.vehicles), 2)

    def test_comparison_uses_validated_plan_outputs(self):
        baseline = self.executor.execute("preview_collection_plan", {})
        recovery = self.executor.execute(
            "simulate_vehicle_failure",
            {"vehicle_code": "V002"},
        )
        compared = self.executor.execute(
            "compare_plan_scenarios",
            {
                "baseline_plan_id": baseline.output["plan_id"],
                "recovery_plan_id": recovery.output["plan_id"],
            },
        )
        self.assertTrue(compared.ok)
        self.assertEqual(compared.output["delta"]["total_vehicle_minutes"]["absolute"], 4.0)
        self.assertEqual(compared.output["delta"]["fleet_makespan_minutes"]["absolute"], 6.0)
        self.assertEqual(compared.output["delta"]["total_distance_km"]["absolute"], 0.2)
        self.assertEqual(
            compared.output["reassigned_jobs"],
            [{
                "container_id": "SIM-C003",
                "from_vehicle": "V002",
                "to_vehicle": "V001",
            }],
        )

    def test_invalid_vehicle_code_is_rejected_by_dynamic_tool_schema(self):
        result = self.executor.execute(
            "simulate_vehicle_failure",
            {"vehicle_code": "V999"},
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_arguments")

    def test_non_object_arguments_are_rejected(self):
        result = self.executor.execute("get_collection_status", [])
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_arguments")

    def test_invalid_tool_call_id_is_rejected(self):
        result = self.executor.execute("get_collection_status", {}, call_id="   ")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_call_id")

    def test_duplicate_tool_call_id_is_rejected(self):
        first = self.executor.execute("get_collection_status", {}, call_id="call-1")
        second = self.executor.execute("get_collection_status", {}, call_id="call-1")
        self.assertTrue(first.ok)
        self.assertFalse(second.ok)
        self.assertEqual(second.error_code, "duplicate_call_id")

    def test_session_tool_call_limit_is_enforced(self):
        executor = AgentToolExecutor(self.session, max_tool_calls=1)
        first = executor.execute("get_collection_status", {})
        second = executor.execute("get_collection_status", {})
        self.assertTrue(first.ok)
        self.assertFalse(second.ok)
        self.assertEqual(second.error_code, "tool_limit_exceeded")

    def test_tool_audit_records_success_and_rejection(self):
        self.executor.execute("get_collection_status", {}, call_id="call-ok")
        self.executor.execute("not_allowed", {}, call_id="call-no")
        self.assertEqual(len(self.session.audit), 2)
        self.assertEqual(self.session.audit[0].status, "success")
        self.assertEqual(self.session.audit[1].error_code, "unknown_tool")

    def test_draft_tool_is_not_exposed_without_explicit_store(self):
        self.assertNotIn("save_plan_draft", self.executor.tool_names)

    def test_validated_synthetic_plan_can_be_persisted_for_review(self):
        with TemporaryDirectory() as directory:
            store = PlanDraftStore(Path(directory) / "drafts.sqlite3")
            executor = AgentToolExecutor(self.session, draft_store=store)
            self.assertIn("save_plan_draft", executor.tool_names)

            baseline = executor.execute("preview_collection_plan", {})
            self.assertTrue(baseline.ok)
            saved = executor.execute(
                "save_plan_draft",
                {"plan_id": baseline.output["plan_id"]},
            )

            self.assertTrue(saved.ok, saved.output)
            self.assertEqual(saved.output["status"], "pending_approval")
            self.assertFalse(saved.output["execution_authorized"])
            draft = store.get_draft(saved.output["draft_id"])
            self.assertTrue(draft["payload"]["validation"]["valid"])
            self.assertEqual(draft["payload"]["plan_id"], baseline.output["plan_id"])

    def test_draft_is_rejected_if_source_snapshot_changes_after_planning(self):
        with TemporaryDirectory() as directory:
            store = PlanDraftStore(Path(directory) / "drafts.sqlite3")
            executor = AgentToolExecutor(self.session, draft_store=store)
            baseline = executor.execute("preview_collection_plan", {})
            self.assertTrue(baseline.ok)

            self.session.planning = FakePlanning(
                jobs=self.planning.jobs,
                vehicles=self.planning.vehicles[:-1],
                excluded_vehicles=self.planning.excluded_vehicles,
            )
            result = executor.execute(
                "save_plan_draft",
                {"plan_id": baseline.output["plan_id"]},
            )

            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, "precondition_failed")
            self.assertIn("source snapshot changed", result.output["message"])
            self.assertEqual(store.list_drafts(), [])

    def test_plan_is_rejected_if_source_snapshot_changes_during_optimization(self):
        original_planning = self.session.planning

        def mutating_runner(planning, _matrix_builder):
            self.session.planning = FakePlanning(
                jobs=original_planning.jobs,
                vehicles=original_planning.vehicles[:-1],
                excluded_vehicles=original_planning.excluded_vehicles,
            )
            return FakeOutcome(planning, recovery=False)

        self.session.plan_runner = mutating_runner
        result = self.executor.execute("preview_collection_plan", {})

        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "precondition_failed")
        self.assertIn("changed during optimization", result.output["message"])
        self.assertEqual(self.session.plans, {})

    def test_recovery_draft_requires_comparison_with_validated_baseline(self):
        with TemporaryDirectory() as directory:
            store = PlanDraftStore(Path(directory) / "drafts.sqlite3")
            executor = AgentToolExecutor(self.session, draft_store=store)
            baseline = executor.execute("preview_collection_plan", {})
            self.assertTrue(baseline.ok)
            recovery = executor.execute(
                "simulate_vehicle_failure", {"vehicle_code": "V002"}
            )
            self.assertTrue(recovery.ok)
            result = executor.execute(
                "save_plan_draft", {"plan_id": recovery.output["plan_id"]}
            )
            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, "precondition_failed")
            self.assertIn("must be compared", result.output["message"])
            self.assertEqual(store.list_drafts(), [])

            compared = executor.execute(
                "compare_plan_scenarios",
                {
                    "baseline_plan_id": baseline.output["plan_id"],
                    "recovery_plan_id": recovery.output["plan_id"],
                },
            )
            self.assertTrue(compared.ok, compared.output)
            saved = executor.execute(
                "save_plan_draft", {"plan_id": recovery.output["plan_id"]}
            )
            self.assertTrue(saved.ok, saved.output)
            draft = store.get_draft(saved.output["draft_id"])
            self.assertTrue(
                draft["payload"]["decision_evidence"]["comparison"][
                    "both_plans_independently_validated"
                ]
            )

    def test_draft_tool_requires_plan_from_current_session(self):
        with TemporaryDirectory() as directory:
            store = PlanDraftStore(Path(directory) / "drafts.sqlite3")
            executor = AgentToolExecutor(self.session, draft_store=store)
            result = executor.execute(
                "save_plan_draft",
                {"plan_id": "plan-from-another-session"},
            )
            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, "precondition_failed")
            self.assertEqual(store.list_drafts(), [])

    def test_draft_tool_rejects_live_or_non_synthetic_sessions(self):
        with TemporaryDirectory() as directory:
            store = PlanDraftStore(Path(directory) / "drafts.sqlite3")
            live_session = AgentSession(
                planning=self.planning,
                failed_vehicle_code="V002",
                matrix_builder=lambda planning: (None, ()),
                plan_runner=lambda planning, builder: FakeOutcome(planning, recovery=False),
                failure_transform=lambda planning, code: planning,
                data_provenance="database_hardware_labeled",
                collection_mode="live",
                simulation=False,
            )
            executor = AgentToolExecutor(live_session, draft_store=store)
            plan = executor.execute("preview_collection_plan", {})
            self.assertTrue(plan.ok)
            result = executor.execute(
                "save_plan_draft",
                {"plan_id": plan.output["plan_id"]},
            )
            self.assertFalse(result.ok)
            self.assertEqual(result.error_code, "precondition_failed")
            self.assertEqual(store.list_drafts(), [])

class SyntheticRoutingModeTests(TestCase):
    def test_osrm_integration_session_retains_the_matrix_provider_base_url(self):
        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {"DAWR_OSRM_URL": "https://osrm.example.test"}):
            session = AgentSession.synthetic_osrm_integration_demo()
        self.assertEqual(session.routing_base_url, "https://osrm.example.test")

    def test_osrm_integration_session_uses_fixture_coordinates_and_fingerprint(self):
        from unittest.mock import patch
        from src.agent_tools import AgentSession
        from src.plan_draft_store import planning_snapshot_fingerprint

        marker = object()
        with patch("src.routing_provider.build_routing_matrix", return_value=marker):
            session = AgentSession.synthetic_osrm_integration_demo()
            matrix, coordinates = session.matrix_builder(session.planning)
            weather_coordinates = session.weather_coordinate_builder()

        self.assertIs(matrix, marker)
        self.assertEqual(session.scenario_id, "synthetic_vehicle_failure_osrm_v1")
        self.assertEqual(session.routing_mode, "osrm_driving")
        self.assertEqual(len(coordinates), 21)
        self.assertEqual(len(weather_coordinates), 13)
        self.assertEqual(len(session.fixture_sha256), 64)
        self.assertNotEqual(
            session.source_snapshot_fingerprint(),
            planning_snapshot_fingerprint(
                session.planning,
                scenario_id=session.scenario_id,
                data_provenance=session.data_provenance,
                collection_mode=session.collection_mode,
            ),
        )

    def test_osrm_mode_calls_external_matrix_builder(self):
        from unittest.mock import patch

        marker = object()
        with patch(
            "src.routing_provider.build_routing_matrix",
            return_value=marker,
        ) as build_routing_matrix:
            session = AgentSession.synthetic_vehicle_failure_demo(
                routing_mode="osrm_driving",
            )
            matrix, coordinates = session.matrix_builder(session.planning)

        self.assertIs(matrix, marker)
        self.assertGreaterEqual(len(coordinates), 2)
        self.assertEqual(session.routing_mode, "osrm_driving")
        build_routing_matrix.assert_called_once_with(
            coordinates,
            mode="osrm_driving",
            osrm_base_url=None,
        )

    def test_osrm_failure_is_not_replaced_by_synthetic_estimate(self):
        from unittest.mock import patch
        from src.road_matrix import RoadRoutingError

        with patch(
            "src.routing_provider.build_routing_matrix",
            side_effect=RoadRoutingError("external service unavailable"),
        ):
            session = AgentSession.synthetic_vehicle_failure_demo(
                routing_mode="osrm_driving",
            )
            with self.assertRaises(RoadRoutingError):
                session.matrix_builder(session.planning)

    def test_model_tool_descriptions_disclose_the_selected_routing_mode(self):
        session = AgentSession.synthetic_vehicle_failure_demo(
            routing_mode="osrm_driving",
        )
        executor = AgentToolExecutor(session)
        definitions = {item.name: item for item in executor.definitions}

        self.assertIn(
            "osrm_driving",
            definitions["preview_collection_plan"].description,
        )
        self.assertIn("OSRM Table API", definitions["preview_collection_plan"].description)
        self.assertIn(
            "osrm_driving",
            definitions["simulate_vehicle_failure"].description,
        )


class AgentSessionIdentityTests(TestCase):
    def test_plan_ids_are_unique_across_sessions(self):
        first = AgentSession.synthetic_vehicle_failure_demo()
        second = AgentSession.synthetic_vehicle_failure_demo()
        self.assertNotEqual(first.next_plan_id("baseline"), second.next_plan_id("baseline"))

class _PhaseTwoFakeModel:
    def __init__(self, turns):
        self.turns = list(turns)

    def respond(self, messages, tools):
        if not self.turns:
            raise AssertionError("Unexpected extra model round")
        self.last_tools = tuple(tools)
        return self.turns.pop(0)


class PhaseTwoAgentRuntimeTests(TestCase):
    def test_model_can_choose_to_persist_a_validated_plan_draft(self):
        import json
        from src.agent_runtime import AgentRuntime, ModelToolCall, ModelTurn

        fixture = AgentToolExecutorTests()
        fixture.setUp()
        with TemporaryDirectory() as directory:
            store = PlanDraftStore(Path(directory) / "drafts.sqlite3")
            executor = AgentToolExecutor(fixture.session, draft_store=store)
            plan_id = f"baseline-{fixture.session.session_id[:12]}-001"
            model = _PhaseTwoFakeModel((
                ModelTurn(tool_calls=(
                    ModelToolCall("call-preview", "preview_collection_plan", "{}"),
                )),
                ModelTurn(tool_calls=(
                    ModelToolCall(
                        "call-save",
                        "save_plan_draft",
                        json.dumps({"plan_id": plan_id}),
                    ),
                )),
                ModelTurn(text="The validated synthetic plan was saved for human review."),
            ))

            result = AgentRuntime(executor).run_turn(
                "Create a validated collection plan and save it for supervisor review.",
                model,
            )

            self.assertIn("save_plan_draft", {tool.name for tool in model.last_tools})
            self.assertEqual([item.tool_name for item in result.tool_results], [
                "preview_collection_plan",
                "save_plan_draft",
            ])
            self.assertEqual(result.model_rounds, 2)
            saved_drafts = store.list_drafts(status="pending_approval")
            self.assertEqual(len(saved_drafts), 1)
            self.assertIn(saved_drafts[0]["draft_id"], result.final_text)
