from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.agent_runtime import ModelTurn
from src.api.app import app


class _FakeModel:
    model = "fake-test-model"

    total_usage = SimpleNamespace(
        input_tokens=10,
        output_tokens=5,
        reasoning_tokens=2,
        thinking_tokens=0,
        total_tokens=15,
    )

    def respond(self, messages, tools):
        return ModelTurn(text="No action was requested in this test.")


class AgentApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "DAWR_PLAN_DRAFT_DB": str(Path(self.temp_dir.name) / "agent-api.sqlite3"),
            "DAWR_AGENT_RUN_DB": str(Path(self.temp_dir.name) / "agent-runs.sqlite3"),
        })
        self.env.start()
        for state_name in ("plan_draft_store", "agent_run_store"):
            if hasattr(app.state, state_name):
                delattr(app.state, state_name)
        self.client_context = TestClient(
            app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 51001),
        )
        self.client = self.client_context.__enter__()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        for state_name in ("plan_draft_store", "agent_run_store"):
            if hasattr(app.state, state_name):
                delattr(app.state, state_name)
        self.env.stop()
        self.temp_dir.cleanup()

    def test_agent_accepts_goal_and_returns_tool_audit_contract(self):
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()):
            response = self.client.post(
                "/api/v1/agent/run",
                json={
                    "goal": "Explain the current synthetic scenario without planning.",
                    "routing_mode": "offline_estimated",
                },
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["model"], "fake-test-model")
        self.assertTrue(body["simulation"])
        self.assertEqual(body["data_provenance"], "synthetic")
        self.assertEqual(body["tool_audit"], [])
        self.assertEqual(body["final_text"], "No action was requested in this test.")
        self.assertFalse(body["execution_authorized"])
        self.assertFalse(body["dispatch_available"])
        self.assertEqual(body["route_map"]["status"], "not_applicable")
        self.assertIsInstance(body["timing"]["route_geometry_ms"], float)
        self.assertEqual(body["timing"]["route_geometry_requests"], 0)

    def test_route_geometry_failure_does_not_invalidate_agent_result(self):
        with patch(
            "src.api.routes.agent._build_model",
            return_value=_FakeModel(),
        ), patch(
            "src.api.routes.agent.build_session_route_map",
            return_value={
                "status": "unavailable",
                "reason_code": "one_or_more_routes_unavailable",
                "request_count": 5,
            },
        ):
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Explain the current synthetic scenario without planning."},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["route_map"]["status"], "unavailable")
        self.assertFalse(body["execution_authorized"])
        self.assertFalse(body["dispatch_available"])

    def test_api_selects_osrm_fixture_explicitly(self):
        from src.agent_tools import AgentSession

        session = AgentSession.synthetic_vehicle_failure_demo(routing_mode="offline_estimated")
        session.scenario_id = "synthetic_vehicle_failure_osrm_v1"
        with patch(
            "src.api.routes.agent.AgentSession.synthetic_osrm_integration_demo",
            return_value=session,
        ), patch("src.api.routes.agent._build_model", return_value=_FakeModel()):
            response = self.client.post(
                "/api/v1/agent/run",
                json={
                    "goal": "Inspect the selected synthetic scenario.",
                    "scenario_id": "synthetic_vehicle_failure_osrm_v1",
                    "routing_mode": "osrm_driving",
                },
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["scenario_id"], "synthetic_vehicle_failure_osrm_v1")

    def test_osrm_fixture_rejects_offline_routing_mode(self):
        response = self.client.post(
            "/api/v1/agent/run",
            json={
                "goal": "Run the road-aligned fixture.",
                "scenario_id": "synthetic_vehicle_failure_osrm_v1",
                "routing_mode": "offline_estimated",
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "scenario_routing_mismatch")

    def test_missing_provider_configuration_returns_sanitized_503(self):
        with patch(
            "src.api.routes.agent._build_model",
            side_effect=ValueError("GEMINI_API_KEY is required for the LLM Agent."),
        ):
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Create a recovery plan."},
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "agent_provider_unavailable")
        self.assertNotIn("GEMINI_API_KEY", response.text)


    def test_agent_runtime_failure_logs_sanitized_provider_reason_locally(self):
        from src.gemini_interactions_model import GeminiInteractionsError

        with patch(
            "src.api.routes.agent._build_model",
            return_value=_FakeModel(),
        ), patch(
            "src.api.routes.agent.AgentRuntime.run_turn",
            side_effect=GeminiInteractionsError(
                "Gemini Interactions API returned HTTP 400 after 1 attempt(s)."
            ),
        ), self.assertLogs("src.api.routes.agent", level="WARNING") as captured:
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Run a bounded synthetic recovery demonstration."},
            )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"]["code"], "agent_run_failed")
        self.assertNotIn("HTTP 400", response.text)
        log_text = "\n".join(captured.output)
        self.assertIn("Gemini Interactions API returned HTTP 400", log_text)
        self.assertIn("run_id=", log_text)
        self.assertIn("tool_audit=[]", log_text)
        self.assertIn("model_round_trip_ms=", log_text)
        self.assertIn("total_model_ms=", log_text)
        self.assertIn("total_tool_ms=", log_text)
        self.assertNotIn("GEMINI_API_KEY", log_text)

    def test_agent_tool_loop_persists_validated_draft_for_human_review(self):
        import json
        from src.agent_runtime import ModelToolCall
        from tests.test_agent_tools import AgentToolExecutorTests

        fixture = AgentToolExecutorTests()
        fixture.setUp()
        session = fixture.session
        plan_id = f"baseline-{session.session_id[:12]}-001"

        class ToolSelectingModel(_FakeModel):
            def __init__(self):
                self.model = "fake-tool-selecting-model"
                self.total_usage = SimpleNamespace(
                    input_tokens=20, output_tokens=10, reasoning_tokens=0,
                    thinking_tokens=0, total_tokens=30,
                )
                self.turns = [
                    ModelTurn(tool_calls=(
                        ModelToolCall("preview-call", "preview_collection_plan", "{}"),
                    )),
                    ModelTurn(tool_calls=(
                        ModelToolCall(
                            "save-call",
                            "save_plan_draft",
                            json.dumps({"plan_id": plan_id}),
                        ),
                    )),
                    ModelTurn(text="Validated synthetic plan saved for human review."),
                ]

            def respond(self, messages, tools):
                return self.turns.pop(0)

        with patch(
            "src.api.routes.agent.AgentSession.synthetic_vehicle_failure_demo",
            return_value=session,
        ), patch(
            "src.api.routes.agent._build_model",
            return_value=ToolSelectingModel(),
        ):
            response = self.client.post(
                "/api/v1/agent/run",
                json={
                    "goal": "Create a validated plan and save it for supervisor review.",
                    "routing_mode": "offline_estimated",
                },
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual([item["tool_name"] for item in body["tool_audit"]], [
            "preview_collection_plan", "save_plan_draft",
        ])
        self.assertEqual(len(body["drafts"]), 1)
        self.assertEqual(body["external_tool_count"], 0)
        self.assertEqual(body["external_tools_used"], [])
        self.assertEqual(
            body["local_integrations_used"][0]["name"],
            "Local SQLite plan-draft store",
        )
        saved = self.client.get(f"/api/v1/approvals/{body['drafts'][0]['draft_id']}")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["draft"]["status"], "pending_approval")
        self.assertFalse(saved.json()["draft"]["execution_authorized"])
        trace = saved.json()["draft"]["payload"]["agent_tool_trace"]
        self.assertEqual([item["tool_name"] for item in trace], ["preview_collection_plan"])

    def test_recovery_draft_can_be_approved_against_its_source_snapshot(self):
        """A recovery transformation must not make its source snapshot stale."""
        import json

        from src.agent_runtime import ModelToolCall
        from src.agent_tools import AgentSession
        from tests.test_agent_tools import FakeOutcome

        session = AgentSession.synthetic_vehicle_failure_demo(
            routing_mode="offline_estimated",
        )
        session.plan_runner = lambda planning, _matrix_builder: FakeOutcome(
            planning,
            recovery=len(planning.vehicles) < len(session.planning.vehicles),
        )
        recovery_plan_id = f"recovery-{session.session_id[:12]}-002"

        class RecoverySelectingModel(_FakeModel):
            def __init__(self):
                self.model = "recovery-approval-test-model"
                self.turns = [
                    ModelTurn(tool_calls=(
                        ModelToolCall("call-preview", "preview_collection_plan", "{}"),
                    )),
                    ModelTurn(tool_calls=(
                        ModelToolCall(
                            "call-recovery",
                            "simulate_vehicle_failure",
                            json.dumps({"vehicle_code": "V002"}),
                        ),
                    )),
                    ModelTurn(tool_calls=(
                        ModelToolCall(
                            "call-compare-recovery",
                            "compare_plan_scenarios",
                            json.dumps({
                                "baseline_plan_id": f"baseline-{session.session_id[:12]}-001",
                                "recovery_plan_id": recovery_plan_id,
                            }),
                        ),
                    )),
                    ModelTurn(tool_calls=(
                        ModelToolCall(
                            "call-save-recovery",
                            "save_plan_draft",
                            json.dumps({"plan_id": recovery_plan_id}),
                        ),
                    )),
                    ModelTurn(text="Validated recovery draft saved for supervisor review."),
                ]

            def respond(self, messages, tools):
                return self.turns.pop(0)

        with patch.object(
            AgentSession,
            "synthetic_vehicle_failure_demo",
            return_value=session,
        ), patch(
            "src.api.routes.agent._build_model",
            return_value=RecoverySelectingModel(),
        ):
            run = self.client.post(
                "/api/v1/agent/run",
                json={
                    "goal": "Recover after V002 becomes unavailable and save the validated plan for review.",
                    "routing_mode": "offline_estimated",
                },
            )

            self.assertEqual(run.status_code, 200, run.text)
            run_body = run.json()
            self.assertEqual(
                [item["tool_name"] for item in run_body["tool_audit"]],
                [
                    "preview_collection_plan",
                    "simulate_vehicle_failure",
                    "compare_plan_scenarios",
                    "save_plan_draft",
                ],
            )
            self.assertEqual(len(run_body["drafts"]), 1)
            draft = run_body["drafts"][0]
            saved_detail = self.client.get(
                f"/api/v1/approvals/{draft['draft_id']}"
            )
            self.assertEqual(saved_detail.status_code, 200, saved_detail.text)
            saved_record = saved_detail.json()["draft"]
            self.assertEqual(
                saved_record["payload"]["source_snapshot_fingerprint"],
                saved_record["snapshot_fingerprint"],
            )
            self.assertEqual(
                saved_record["payload"]["routing_mode"],
                "offline_estimated",
            )
            self.assertTrue(
                saved_record["payload"]["decision_evidence"]["comparison"][
                    "both_plans_independently_validated"
                ]
            )

            approval = self.client.post(
                f"/api/v1/approvals/{draft['draft_id']}/decision",
                headers={"Origin": "http://127.0.0.1"},
                json={
                    "decision": "approved",
                    "expected_version": draft["version"],
                    "expected_snapshot_fingerprint": draft["snapshot_fingerprint"],
                },
            )

        self.assertEqual(approval.status_code, 200, approval.text)
        approval_body = approval.json()
        self.assertEqual(approval_body["draft"]["status"], "approved")
        self.assertFalse(approval_body["execution_authorized"])
        self.assertFalse(approval_body["dispatch_available"])
        detail = self.client.get(f"/api/v1/approvals/{draft['draft_id']}")
        self.assertEqual(detail.status_code, 200, detail.text)
        events = detail.json()["events"]
        self.assertEqual(
            [event["event_type"] for event in events],
            ["created", "approved"],
        )

    def test_only_successful_osrm_is_counted_as_an_external_tool(self):
        fake_result = SimpleNamespace(
            final_text="A synthetic plan preview used the mocked OSRM result.",
            model_rounds=1,
            tool_results=(SimpleNamespace(
                tool_name="preview_collection_plan",
                ok=True,
                output={"matrix_source": "osrm_driving"},
                error_code=None,
            ),),
        )
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()), patch(
            "src.api.routes.agent.AgentRuntime.run_turn", return_value=fake_result
        ):
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Preview the synthetic plan.", "routing_mode": "osrm_driving"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["external_tool_count"], 1)
        self.assertEqual(body["external_tools_used"][0]["name"], "OSRM Table API")
        self.assertEqual(body["local_integrations_used"], [])

    def test_agent_runtime_can_select_and_execute_open_meteo_tool(self):
        from src.agent_runtime import ModelToolCall

        class WeatherSelectingModel(_FakeModel):
            def __init__(self):
                self.turns = [
                    ModelTurn(tool_calls=(ModelToolCall("weather-call", "get_operational_weather", "{}"),)),
                    ModelTurn(text="Weather context retrieved for the synthetic scenario."),
                ]

            def respond(self, messages, tools):
                self.assert_weather_tool_available = any(
                    item.name == "get_operational_weather" for item in tools
                )
                return self.turns.pop(0)

        weather_payload = {
            "provider": "Open-Meteo Forecast API",
            "location_scope": "synthetic_scenario_centroid",
            "latitude": 31.0,
            "longitude": 35.08,
            "current": {"temperature_c": 19.0},
        }
        with patch("src.api.routes.agent._build_model", return_value=WeatherSelectingModel()), patch(
            "src.api.routes.agent.fetch_open_meteo_forecast", return_value=weather_payload
        ) as weather_fetcher:
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Retrieve weather context for the synthetic collection area.", "routing_mode": "offline_estimated"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["external_tool_count"], 1)
        self.assertEqual(body["external_tools_used"][0]["name"], "Open-Meteo Forecast API")
        self.assertTrue(any(item["tool_name"] == "get_operational_weather" and item["ok"] for item in body["tool_results"]))
        weather_fetcher.assert_called_once()

    def test_only_successful_open_meteo_call_is_counted_as_external_tool(self):
        fake_result = SimpleNamespace(
            final_text="Weather context retrieved from Open-Meteo.",
            model_rounds=1,
            tool_results=(SimpleNamespace(
                tool_name="get_operational_weather",
                ok=True,
                output={
                    "provider": "Open-Meteo Forecast API",
                    "location_scope": "synthetic_scenario_centroid",
                },
                error_code=None,
            ),),
        )
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()), patch(
            "src.api.routes.agent.AgentRuntime.run_turn", return_value=fake_result
        ):
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Check weather context for the synthetic plan.", "routing_mode": "offline_estimated"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["external_tool_count"], 1)
        self.assertEqual(body["external_tools_used"][0]["name"], "Open-Meteo Forecast API")

    def test_two_successful_external_integrations_are_reported_independently(self):
        fake_result = SimpleNamespace(
            final_text="The road matrix and weather context were both retrieved successfully.",
            model_rounds=2,
            tool_results=(
                SimpleNamespace(
                    tool_name="preview_collection_plan",
                    ok=True,
                    output={"matrix_source": "osrm_driving"},
                    error_code=None,
                ),
                SimpleNamespace(
                    tool_name="get_operational_weather",
                    ok=True,
                    output={
                        "provider": "Open-Meteo Forecast API",
                        "location_scope": "synthetic_scenario_centroid",
                    },
                    error_code=None,
                ),
            ),
        )
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()), patch(
            "src.api.routes.agent.AgentRuntime.run_turn", return_value=fake_result
        ):
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Preview a plan and include weather context.", "routing_mode": "osrm_driving"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["external_tool_count"], 2)
        self.assertEqual(
            [item["name"] for item in body["external_tools_used"]],
            ["OSRM Table API", "Open-Meteo Forecast API"],
        )
        self.assertEqual(body["local_integrations_used"], [])

    def test_failed_open_meteo_call_is_not_counted_as_external_tool(self):
        fake_result = SimpleNamespace(
            final_text="Weather service unavailable; no weather values were used.",
            model_rounds=1,
            tool_results=(SimpleNamespace(
                tool_name="get_operational_weather",
                ok=False,
                output={"message": "Open-Meteo weather context is unavailable."},
                error_code="external_service_unavailable",
            ),),
        )
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()), patch(
            "src.api.routes.agent.AgentRuntime.run_turn", return_value=fake_result
        ):
            response = self.client.post(
                "/api/v1/agent/run",
                json={"goal": "Check weather context for the synthetic plan.", "routing_mode": "offline_estimated"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["external_tool_count"], 0)
        self.assertEqual(body["external_tools_used"], [])

    def test_invalid_routing_mode_is_rejected_by_request_schema(self):
        response = self.client.post(
            "/api/v1/agent/run",
            json={"goal": "Plan collections", "routing_mode": "guess"},
        )
        self.assertEqual(response.status_code, 422)

    def test_non_loopback_client_is_rejected(self):
        with TestClient(
            app,
            base_url="http://example.test",
            client=("192.0.2.11", 51001),
        ) as remote_client:
            response = remote_client.post(
                "/api/v1/agent/run",
                json={"goal": "Plan collections"},
            )
        self.assertEqual(response.status_code, 403)



    def test_same_idempotency_key_replays_completed_response_without_second_model_call(self):
        import uuid
        key = str(uuid.uuid4())
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()) as build_model, patch(
            "src.api.routes.agent.build_session_route_map",
            return_value={"status": "ready", "map_revision": "route-map-v1"},
        ):
            first = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "Explain the current synthetic scenario without planning."},
            )
            second = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "Explain the current synthetic scenario without planning."},
            )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["run_id"], second.json()["run_id"])
        self.assertFalse(first.json()["idempotent_replay"])
        self.assertTrue(second.json()["idempotent_replay"])
        self.assertEqual(first.json()["route_map"], {"status": "ready", "map_revision": "route-map-v1"})
        self.assertEqual(second.json()["route_map"], first.json()["route_map"])
        build_model.assert_called_once()

    def test_idempotency_key_cannot_be_reused_for_different_goal(self):
        import uuid
        key = str(uuid.uuid4())
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()):
            first = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "First goal."},
            )
            second = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "Different goal."},
            )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(second.json()["detail"]["code"], "idempotency_key_conflict")

    def test_running_agent_run_can_be_polled_without_reexecution(self):
        import uuid
        from src.api.routes.agent import AgentRunRequest, _request_fingerprint
        from src.agent_run_store import AgentRunStore
        store = AgentRunStore(os.environ["DAWR_AGENT_RUN_DB"])
        key = str(uuid.uuid4())
        body = AgentRunRequest(goal="A pending run.")
        store.claim(key, _request_fingerprint(body), run_id="run-pending")
        with patch("src.api.routes.agent._build_model") as build_model:
            response = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "A pending run."},
            )
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["status"], "running")
        build_model.assert_not_called()
        polled = self.client.get(f"/api/v1/agent/runs/{key}")
        self.assertEqual(polled.status_code, 200, polled.text)
        self.assertEqual(polled.json()["status"], "running")

    def test_completed_agent_run_status_endpoint_returns_cached_result(self):
        import uuid
        key = str(uuid.uuid4())
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()):
            response = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "Read status only."},
            )
        self.assertEqual(response.status_code, 200, response.text)
        polled = self.client.get(f"/api/v1/agent/runs/{key}")
        self.assertEqual(polled.status_code, 200, polled.text)
        self.assertEqual(polled.json()["status"], "completed")
        self.assertEqual(polled.json()["result"]["run_id"], response.json()["run_id"])

    def test_failed_idempotent_run_is_not_reexecuted_on_retry(self):
        import uuid
        from src.agent_runtime import AgentProtocolError
        key = str(uuid.uuid4())
        with patch("src.api.routes.agent._build_model", return_value=_FakeModel()) as build_model, patch(
            "src.api.routes.agent.AgentRuntime.run_turn",
            side_effect=AgentProtocolError("bounded protocol failure"),
        ):
            first = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "A request that fails once."},
            )
            second = self.client.post(
                "/api/v1/agent/run",
                headers={"Idempotency-Key": key},
                json={"goal": "A request that fails once."},
            )
        self.assertEqual(first.status_code, 502)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(second.json()["detail"]["code"], "agent_run_previously_failed")
        build_model.assert_called_once()
        status_response = self.client.get(f"/api/v1/agent/runs/{key}")
        self.assertEqual(status_response.json()["status"], "failed")


if __name__ == "__main__":
    unittest.main()
