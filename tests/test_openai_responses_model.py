from __future__ import annotations

import io
import json
import unittest
from copy import deepcopy
from importlib.util import find_spec
from unittest import skipUnless
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from src.agent_runtime import AgentMessage, AgentRuntime
from src.agent_tools import (
    AgentSession, AgentToolExecutor, ToolDefinition, ToolExecutionResult,
)
from src.gemini_interactions_model import DAWR_AGENT_INSTRUCTIONS as GEMINI_AGENT_INSTRUCTIONS
from src.openai_responses_model import (
    DAWR_AGENT_INSTRUCTIONS,
    DEFAULT_MODEL,
    MAX_RESPONSE_BYTES,
    OpenAIResponsesError,
    OpenAIResponsesModel,
)


class _FakeHTTPResponse:
    def __init__(self, payload_or_bytes):
        if isinstance(payload_or_bytes, dict):
            body = json.dumps(payload_or_bytes, separators=(",", ":")).encode("utf-8")
        else:
            body = payload_or_bytes
        self._body = io.BytesIO(body)

    def read(self, size=-1):
        return self._body.read(size)

    def close(self):
        self._body.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _response(output, *, status="completed", usage=None):
    return {
        "id": "resp-test",
        "status": status,
        "output": output,
        "usage": usage or {
            "input_tokens": 25,
            "output_tokens": 13,
            "total_tokens": 38,
            "output_tokens_details": {"reasoning_tokens": 4},
        },
    }


def _message(text):
    return {
        "id": "msg-test",
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text}],
    }


def _state_snapshot(model):
    return (
        deepcopy(model._history),
        dict(model._pending_calls),
        model._processed_message_count,
        model._initialized,
    )


_HAS_DEMO_RUNTIME = find_spec("pyvrp") is not None and find_spec("sqlalchemy") is not None


class OpenAIResponsesModelTests(unittest.TestCase):
    def _model(self, **kwargs):
        return OpenAIResponsesModel(api_key="test-secret", **kwargs)

    def _tools(self):
        return AgentToolExecutor(AgentSession.synthetic_vehicle_failure_demo()).definitions

    def test_initial_request_uses_responses_api_stateless_and_strict_tools(self):
        model = self._model()
        captured = []

        def fake_urlopen(request, timeout):
            captured.append((request, timeout))
            return _FakeHTTPResponse(_response([_message("Ready.")]))

        with patch("src.openai_responses_model.urlopen", side_effect=fake_urlopen):
            turn = model.respond(
                (AgentMessage(role="user", content="Check status"),), self._tools()
            )

        self.assertEqual(turn.text, "Ready.")
        request, timeout = captured[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(timeout, 90.0)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-secret")
        self.assertEqual(request.get_header("Accept"), "application/json")
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], DEFAULT_MODEL)
        self.assertFalse(body["store"])
        self.assertTrue(body["parallel_tool_calls"])
        self.assertEqual(body["reasoning"], {"effort": "low"})
        self.assertEqual(body["instructions"], DAWR_AGENT_INSTRUCTIONS)
        self.assertEqual(body["input"], [{"role": "user", "content": "Check status"}])
        self.assertTrue(all(tool["strict"] is True for tool in body["tools"]))
        self.assertEqual(body["tools"][0]["name"], "get_collection_status")
        self.assertEqual(body["tools"][0]["parameters"]["additionalProperties"], False)
        self.assertEqual(body["tools"][2]["parameters"]["required"], ["vehicle_code"])

    def test_multiple_text_parts_are_joined_with_real_newlines(self):
        model = self._model()
        output = [{
            "id": "msg-multiple-text",
            "type": "message",
            "role": "assistant",
            "content": [
                {"type": "output_text", "text": "First paragraph."},
                {"type": "output_text", "text": "Second paragraph."},
            ],
        }]

        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(_response(output)),
        ):
            turn = model.respond(
                (AgentMessage(role="user", content="Explain the result"),),
                self._tools(),
            )

        self.assertEqual(turn.text, "First paragraph.\nSecond paragraph.")

    def test_tool_call_replays_all_output_items_and_matches_tool_result(self):
        model = self._model()
        tools = self._tools()
        first_output = [
            {"id": "rs_1", "type": "reasoning", "encrypted_content": "opaque-reasoning"},
            {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "call-1",
                "name": "get_collection_status",
                "arguments": "{}",
                "status": "completed",
            },
        ]
        captured = []

        def fake_urlopen(request, timeout):
            captured.append(json.loads(request.data.decode("utf-8")))
            if len(captured) == 1:
                return _FakeHTTPResponse(_response(first_output))
            return _FakeHTTPResponse(_response([_message("There are 18 synthetic jobs.")]))

        with patch("src.openai_responses_model.urlopen", side_effect=fake_urlopen):
            first = model.respond((AgentMessage(role="user", content="Check status"),), tools)
            second = model.respond((
                AgentMessage(role="user", content="Check status"),
                AgentMessage(role="assistant", content="", tool_calls=first.tool_calls),
                AgentMessage(
                    role="tool", content='{"ok":true}',
                    tool_call_id="call-1", tool_name="get_collection_status",
                ),
            ), tools)

        self.assertEqual(first.tool_calls[0].call_id, "call-1")
        self.assertEqual(first.tool_calls[0].arguments, {})
        self.assertEqual(second.text, "There are 18 synthetic jobs.")
        self.assertEqual(captured[1]["input"][:3], [
            {"role": "user", "content": "Check status"},
            first_output[0],
            first_output[1],
        ])
        self.assertEqual(captured[1]["input"][3], {
            "type": "function_call_output",
            "call_id": "call-1",
            "output": '{"ok":true}',
        })

    def test_openai_and_gemini_share_identical_agent_safety_instructions(self):
        self.assertEqual(DAWR_AGENT_INSTRUCTIONS, GEMINI_AGENT_INSTRUCTIONS)
        self.assertIn("temporary in-memory preview or simulation artifacts", DAWR_AGENT_INSTRUCTIONS)
        self.assertIn("cannot approve, persist, activate, dispatch", DAWR_AGENT_INSTRUCTIONS)

    def test_tool_history_update_is_transactional_for_multiple_pending_calls(self):
        model = self._model()
        tools = self._tools()
        first_output = [
            {
                "id": "fc-1", "type": "function_call", "call_id": "call-1",
                "name": "get_collection_status", "arguments": "{}", "status": "completed",
            },
            {
                "id": "fc-2", "type": "function_call", "call_id": "call-2",
                "name": "preview_collection_plan", "arguments": "{}", "status": "completed",
            },
        ]
        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(_response(first_output)),
        ):
            first = model.respond((AgentMessage(role="user", content="Run tools"),), tools)

        history_before = deepcopy(model._history)
        pending_before = dict(model._pending_calls)
        user = AgentMessage(role="user", content="Run tools")
        assistant = AgentMessage(role="assistant", content="", tool_calls=first.tool_calls)
        valid_first = AgentMessage(
            role="tool", content='{"ok":true}',
            tool_call_id="call-1", tool_name="get_collection_status",
        )
        invalid_second = AgentMessage(
            role="tool", content='{"ok":true}',
            tool_call_id="call-2", tool_name="wrong_tool_name",
        )
        with self.assertRaisesRegex(OpenAIResponsesError, "does not match"):
            model.respond((user, assistant, valid_first, invalid_second), tools)

        self.assertEqual(model._history, history_before)
        self.assertEqual(model._pending_calls, pending_before)
        self.assertEqual(model._processed_message_count, 1)

        valid_second = AgentMessage(
            role="tool", content='{"ok":true}',
            tool_call_id="call-2", tool_name="preview_collection_plan",
        )
        captured = []

        def fake_urlopen(request, timeout):
            captured.append(json.loads(request.data.decode("utf-8")))
            return _FakeHTTPResponse(_response([_message("Both results received.")]))

        with patch("src.openai_responses_model.urlopen", side_effect=fake_urlopen):
            second = model.respond((user, assistant, valid_first, valid_second), tools)

        self.assertEqual(second.text, "Both results received.")
        replayed = [
            item for item in captured[0]["input"]
            if item.get("type") == "function_call_output"
        ]
        self.assertEqual([item["call_id"] for item in replayed], ["call-1", "call-2"])
        self.assertEqual(len(replayed), 2)

    @skipUnless(_HAS_DEMO_RUNTIME, "Requires PyVRP and SQLAlchemy")
    def test_agent_runtime_completes_full_recovery_sequence_through_openai_adapter(self):
        model = self._model()
        session = AgentSession.synthetic_vehicle_failure_demo()
        executor = AgentToolExecutor(session)
        captured = []

        def tool_outputs(request_body):
            return [
                json.loads(item["output"])
                for item in request_body["input"]
                if item.get("type") == "function_call_output"
            ]

        def fake_urlopen(request, timeout):
            body = json.loads(request.data.decode("utf-8"))
            captured.append(body)
            results = tool_outputs(body)
            if len(results) == 0:
                output = [{
                    "id": "rs-baseline", "type": "reasoning",
                    "encrypted_content": "opaque-baseline-reasoning",
                }, {
                    "id": "fc-baseline", "type": "function_call",
                    "call_id": "call-baseline", "name": "preview_collection_plan",
                    "arguments": "{}", "status": "completed",
                }]
            elif len(results) == 1:
                self.assertTrue(results[0]["ok"], results[0])
                output = [{
                    "id": "rs-failure", "type": "reasoning",
                    "encrypted_content": "opaque-failure-reasoning",
                }, {
                    "id": "fc-failure", "type": "function_call",
                    "call_id": "call-failure", "name": "simulate_vehicle_failure",
                    "arguments": json.dumps({"vehicle_code": "V002"}),
                    "status": "completed",
                }]
            elif len(results) == 2:
                self.assertTrue(all(item["ok"] for item in results), results)
                baseline_id = results[0]["output"]["plan_id"]
                recovery_id = results[1]["output"]["plan_id"]
                output = [{
                    "id": "rs-compare", "type": "reasoning",
                    "encrypted_content": "opaque-compare-reasoning",
                }, {
                    "id": "fc-compare", "type": "function_call",
                    "call_id": "call-compare", "name": "compare_plan_scenarios",
                    "arguments": json.dumps({
                        "baseline_plan_id": baseline_id,
                        "recovery_plan_id": recovery_id,
                    }),
                    "status": "completed",
                }]
            elif len(results) == 3:
                self.assertTrue(all(item["ok"] for item in results), results)
                comparison = results[-1]["output"]
                self.assertTrue(comparison["both_plans_independently_validated"])
                return _FakeHTTPResponse(_response([_message(
                    "The baseline and recovery plans were independently validated."
                )]))
            else:
                raise AssertionError("Unexpected extra tool round.")
            return _FakeHTTPResponse(_response(output))

        with patch("src.openai_responses_model.urlopen", side_effect=fake_urlopen) as opener:
            result = AgentRuntime(executor, max_model_rounds=4).run_turn(
                "Simulate V002 failing before execution, validate recovery, and compare plans.",
                model,
            )

        self.assertEqual(opener.call_count, 4)
        self.assertEqual(result.model_rounds, 4)
        self.assertIn("independently validated", result.final_text)
        self.assertEqual(
            [item.tool_name for item in session.audit],
            ["preview_collection_plan", "simulate_vehicle_failure", "compare_plan_scenarios"],
        )
        self.assertTrue(all(item.ok for item in result.tool_results))
        self.assertTrue(result.tool_results[-1].output["both_plans_independently_validated"])
        self.assertEqual(len(session.plans), 2)
        self.assertTrue(all(item.outcome.valid for item in session.plans.values()))
        self.assertTrue(all(body["store"] is False for body in captured))
        self.assertTrue(all(body["parallel_tool_calls"] is True for body in captured))
        self.assertEqual(captured[1]["input"][1]["type"], "reasoning")
        self.assertNotIn("context", captured[0]["reasoning"])

    def test_agent_runtime_batches_independent_calls_and_saves_recovery_in_three_openai_rounds(self):
        model = self._model()

        class _BatchingExecutor:
            def __init__(self):
                self.calls = []
                schemas = {
                    "get_collection_status": {},
                    "get_operational_weather": {},
                    "preview_collection_plan": {},
                    "simulate_vehicle_failure": {"vehicle_code": {"type": "string"}},
                    "compare_plan_scenarios": {
                        "baseline_plan_id": {"type": "string"},
                        "recovery_plan_id": {"type": "string"},
                    },
                    "save_plan_draft": {"plan_id": {"type": "string"}},
                }
                self.definitions = tuple(
                    ToolDefinition(
                        name=name,
                        description=f"Synthetic test tool: {name}",
                        parameters={
                            "type": "object",
                            "properties": properties,
                            "required": list(properties),
                            "additionalProperties": False,
                        },
                    )
                    for name, properties in schemas.items()
                )

            @property
            def remaining_tool_calls(self):
                return 12 - len(self.calls)

            def execute(self, name, arguments, *, call_id):
                parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
                self.calls.append((name, parsed))
                outputs = {
                    "get_collection_status": {"job_count": 18, "data_provenance": "synthetic"},
                    "get_operational_weather": {"provider": "Open-Meteo Forecast API"},
                    "preview_collection_plan": {
                        "plan_id": "baseline-test", "valid": True,
                        "validation": {"valid": True},
                    },
                    "simulate_vehicle_failure": {
                        "plan_id": "recovery-test", "valid": True,
                        "validation": {"valid": True},
                    },
                    "compare_plan_scenarios": {
                        "both_plans_independently_validated": True,
                        "baseline": {
                            "served_job_count": 18,
                            "total_vehicle_minutes": 191.1,
                            "total_distance_km": 40.67,
                        },
                        "recovery": {
                            "served_job_count": 18,
                            "total_vehicle_minutes": 195.93,
                            "total_distance_km": 41.97,
                        },
                    },
                    "save_plan_draft": {
                        "draft_id": "draft-test-001",
                        "status": "pending_approval",
                        "execution_authorized": False,
                    },
                }
                return ToolExecutionResult(
                    call_id=call_id,
                    tool_name=name,
                    ok=True,
                    output=outputs[name],
                )

        executor = _BatchingExecutor()
        captured = []

        def tool_outputs(request_body):
            return [
                json.loads(item["output"])
                for item in request_body["input"]
                if item.get("type") == "function_call_output"
            ]

        def function_call(call_id, name, arguments):
            return {
                "id": f"fc-{call_id}",
                "type": "function_call",
                "call_id": call_id,
                "name": name,
                "arguments": json.dumps(arguments),
                "status": "completed",
            }

        def fake_urlopen(request, timeout):
            body = json.loads(request.data.decode("utf-8"))
            captured.append(body)
            results = tool_outputs(body)

            if len(results) == 0:
                # Independent context and baseline calls share one model turn.
                output = [
                    {"id": "rs-initial", "type": "reasoning", "encrypted_content": "opaque"},
                    function_call("call-status", "get_collection_status", {}),
                    function_call("call-weather", "get_operational_weather", {}),
                    function_call("call-baseline", "preview_collection_plan", {}),
                ]
            elif len(results) == 3:
                self.assertTrue(all(item["ok"] for item in results), results)
                output = [
                    {"id": "rs-recovery", "type": "reasoning", "encrypted_content": "opaque"},
                    function_call(
                        "call-recovery", "simulate_vehicle_failure",
                        {"vehicle_code": "V002"},
                    ),
                ]
            elif len(results) == 4:
                self.assertTrue(all(item["ok"] for item in results), results)
                output = [
                    {"id": "rs-final-batch", "type": "reasoning", "encrypted_content": "opaque"},
                    function_call(
                        "call-compare", "compare_plan_scenarios",
                        {
                            "baseline_plan_id": "baseline-test",
                            "recovery_plan_id": "recovery-test",
                        },
                    ),
                    function_call(
                        "call-save", "save_plan_draft",
                        {"plan_id": "recovery-test"},
                    ),
                ]
            else:
                raise AssertionError("Unexpected OpenAI tool-call round.")

            return _FakeHTTPResponse(_response(output))

        with patch(
            "src.openai_responses_model.urlopen", side_effect=fake_urlopen
        ) as opener:
            result = AgentRuntime(executor, max_model_rounds=3).run_turn(
                "Check collection and weather, plan with the baseline, simulate V002 failure, "
                "compare the validated plans, and save the recovery draft for human review.",
                model,
            )

        self.assertEqual(opener.call_count, 3)
        self.assertEqual(result.model_rounds, 3)
        self.assertEqual(
            [name for name, _arguments in executor.calls],
            [
                "get_collection_status",
                "get_operational_weather",
                "preview_collection_plan",
                "simulate_vehicle_failure",
                "compare_plan_scenarios",
                "save_plan_draft",
            ],
        )
        self.assertEqual(executor.calls[-1][1], {"plan_id": "recovery-test"})
        self.assertTrue(all(item.ok for item in result.tool_results))
        self.assertIn("draft-test-001", result.final_text)
        self.assertIn("بانتظار مراجعة المشرف", result.final_text)
        self.assertTrue(all(body["parallel_tool_calls"] is True for body in captured))
        self.assertTrue(all(body["store"] is False for body in captured))

    def test_agent_runtime_executes_only_the_local_allowlisted_status_tool(self):
        model = self._model()
        outputs = [
            _response([{
                "id": "fc_status",
                "type": "function_call",
                "call_id": "call-status",
                "name": "get_collection_status",
                "arguments": "{}",
                "status": "completed",
            }]),
            _response([_message("The synthetic scenario contains 18 eligible jobs.")]),
        ]

        def fake_urlopen(request, timeout):
            return _FakeHTTPResponse(outputs.pop(0))

        session = AgentSession.synthetic_vehicle_failure_demo()
        executor = AgentToolExecutor(session)
        with patch("src.openai_responses_model.urlopen", side_effect=fake_urlopen):
            result = AgentRuntime(executor).run_turn("How many eligible jobs?", model)

        self.assertEqual(result.final_text, "The synthetic scenario contains 18 eligible jobs.")
        self.assertEqual(result.model_rounds, 2)
        self.assertEqual(len(result.tool_results), 1)
        self.assertTrue(result.tool_results[0].ok)
        self.assertEqual(result.tool_results[0].output["job_count"], 18)
        self.assertEqual([item.tool_name for item in session.audit], ["get_collection_status"])
        self.assertFalse(result.tool_results[0].output["execution_authorized"])
        self.assertEqual(model.total_usage.input_tokens, 50)
        self.assertEqual(model.total_usage.reasoning_tokens, 8)

    def test_malformed_and_duplicate_function_calls_are_rejected(self):
        bad_outputs = [
            [{"type": "function_call", "call_id": "c1", "name": "get_collection_status", "arguments": "[1]"}],
            [
                {"type": "function_call", "call_id": "same", "name": "get_collection_status", "arguments": "{}"},
                {"type": "function_call", "call_id": "same", "name": "preview_collection_plan", "arguments": "{}"},
            ],
            [{"type": "function_call", "call_id": "c1", "name": "get_collection_status", "arguments": "{"}],
        ]
        for output in bad_outputs:
            with self.subTest(output=output):
                model = self._model()
                with patch(
                    "src.openai_responses_model.urlopen",
                    return_value=_FakeHTTPResponse(_response(output)),
                ):
                    with self.assertRaises(OpenAIResponsesError):
                        model.respond((AgentMessage(role="user", content="Check"),), self._tools())
                self.assertEqual(_state_snapshot(model), ([], {}, 0, False))

    def test_mismatched_tool_result_id_or_name_is_rejected(self):
        model = self._model()
        payload = _response([{
            "type": "function_call", "call_id": "call-1",
            "name": "get_collection_status", "arguments": "{}",
        }])
        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(payload),
        ):
            first = model.respond((AgentMessage(role="user", content="Check"),), self._tools())

        bad_messages = (
            AgentMessage(role="user", content="Check"),
            AgentMessage(role="assistant", content="", tool_calls=first.tool_calls),
            AgentMessage(
                role="tool", content="{}", tool_call_id="wrong-id",
                tool_name="get_collection_status",
            ),
        )
        before = _state_snapshot(model)
        with self.assertRaisesRegex(OpenAIResponsesError, "does not match"):
            model.respond(bad_messages, self._tools())
        self.assertEqual(_state_snapshot(model), before)

    def test_incomplete_response_is_rejected(self):
        model = self._model()
        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(_response([], status="incomplete")),
        ):
            with self.assertRaisesRegex(OpenAIResponsesError, "incomplete"):
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())
        self.assertEqual(_state_snapshot(model), ([], {}, 0, False))

    def test_failed_followup_provider_turn_preserves_state_and_allows_retry(self):
        model = self._model()
        tools = self._tools()
        user = AgentMessage(role="user", content="Check")
        call_output = [{
            "type": "function_call", "call_id": "call-1",
            "name": "get_collection_status", "arguments": "{}",
        }]
        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(_response(call_output)),
        ):
            first = model.respond((user,), tools)

        followup = (
            user,
            AgentMessage(role="assistant", content="", tool_calls=first.tool_calls),
            AgentMessage(
                role="tool", content='{"ok":true}',
                tool_call_id="call-1", tool_name="get_collection_status",
            ),
        )
        before = _state_snapshot(model)

        with patch(
            "src.openai_responses_model.urlopen",
            side_effect=URLError("private transport detail"),
        ):
            with self.assertRaisesRegex(OpenAIResponsesError, "network or timeout"):
                model.respond(followup, tools)
        self.assertEqual(_state_snapshot(model), before)

        duplicate_output = [
            {
                "type": "function_call", "call_id": "dup",
                "name": "get_collection_status", "arguments": "{}",
            },
            {
                "type": "function_call", "call_id": "dup",
                "name": "preview_collection_plan", "arguments": "{}",
            },
        ]
        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(_response(duplicate_output)),
        ):
            with self.assertRaisesRegex(OpenAIResponsesError, "malformed or duplicate"):
                model.respond(followup, tools)
        self.assertEqual(_state_snapshot(model), before)

        captured = []
        def retry_urlopen(request, timeout):
            captured.append(json.loads(request.data.decode("utf-8")))
            return _FakeHTTPResponse(_response([_message("Recovered safely.")]))
        with patch("src.openai_responses_model.urlopen", side_effect=retry_urlopen):
            final = model.respond(followup, tools)

        self.assertEqual(final.text, "Recovered safely.")
        replayed = [
            item for item in captured[0]["input"]
            if item.get("type") == "function_call_output"
        ]
        self.assertEqual([item["call_id"] for item in replayed], ["call-1"])
        self.assertEqual(len(replayed), 1)

    def test_http_error_is_sanitized_and_not_retried(self):
        model = self._model()
        error_body = io.BytesIO(b'{"error":"private response body"}')
        error = HTTPError(
            "https://api.openai.com/v1/responses", 429, "Rate limited",
            hdrs=None, fp=error_body,
        )
        with patch("src.openai_responses_model.urlopen", side_effect=error) as opener:
            with self.assertRaisesRegex(OpenAIResponsesError, "HTTP 429") as caught:
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())
        self.assertEqual(opener.call_count, 1)
        self.assertTrue(error_body.closed)
        self.assertNotIn("test-secret", str(caught.exception))
        self.assertNotIn("private response body", str(caught.exception))

    def test_network_error_is_sanitized_without_retry(self):
        model = self._model()
        with patch(
            "src.openai_responses_model.urlopen", side_effect=URLError("private detail")
        ) as opener:
            with self.assertRaisesRegex(OpenAIResponsesError, "network or timeout") as caught:
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())
        self.assertEqual(opener.call_count, 1)
        self.assertNotIn("private detail", str(caught.exception))
        self.assertEqual(_state_snapshot(model), ([], {}, 0, False))

    def test_request_size_limit_is_enforced_before_network_call(self):
        model = self._model()
        with patch("src.openai_responses_model.urlopen") as opener:
            with self.assertRaisesRegex(OpenAIResponsesError, "request exceeds the size limit"):
                model.respond((AgentMessage(role="user", content="x" * 1_100_000),), self._tools())
        opener.assert_not_called()

    def test_response_size_limit_is_enforced(self):
        model = self._model()
        oversized = b"{" + (b" " * MAX_RESPONSE_BYTES) + b"}"
        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(oversized),
        ):
            with self.assertRaisesRegex(OpenAIResponsesError, "response exceeds the size limit"):
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())

    def test_invalid_json_response_is_rejected(self):
        model = self._model()
        with patch(
            "src.openai_responses_model.urlopen",
            return_value=_FakeHTTPResponse(b"not-json"),
        ):
            with self.assertRaisesRegex(OpenAIResponsesError, "invalid UTF-8 or JSON"):
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())

    def test_configuration_validation(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                OpenAIResponsesModel()
        with self.assertRaisesRegex(ValueError, "reasoning_effort"):
            self._model(reasoning_effort="extreme")
        with self.assertRaisesRegex(ValueError, "timeout_seconds"):
            self._model(timeout_seconds=float("inf"))
        with self.assertRaisesRegex(ValueError, "max_output_tokens"):
            self._model(max_output_tokens=1)

    def test_strict_schema_rejects_optional_or_open_objects(self):
        model = self._model()
        invalid_tool = type("Tool", (), {
            "name": "bad_tool",
            "description": "Invalid schema",
            "parameters": {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": [],
                "additionalProperties": False,
            },
        })()
        with self.assertRaisesRegex(OpenAIResponsesError, "strict mode"):
            model._format_tools([invalid_tool])


if __name__ == "__main__":
    unittest.main()
