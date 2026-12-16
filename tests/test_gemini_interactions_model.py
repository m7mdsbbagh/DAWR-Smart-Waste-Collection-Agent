from __future__ import annotations

import io
import json
from copy import deepcopy
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError

from src.agent_runtime import AgentMessage, AgentRuntime
from src.agent_tools import AgentSession, AgentToolExecutor
from src.gemini_interactions_model import (
    DAWR_AGENT_INSTRUCTIONS,
    GeminiInteractionsError,
    GeminiInteractionsModel,
    MAX_RESPONSE_BYTES,
)


def _sse_payload(payload):
    events = []

    def add(event_type, data):
        value = dict(data)
        value["event_type"] = event_type
        events.append(f"event: {event_type}\ndata: {json.dumps(value, separators=(',', ':'))}\n\n")

    add("interaction.created", {
        "interaction": {"id": payload.get("id"), "status": "in_progress"},
    })
    add("interaction.status_update", {"status": "in_progress"})

    for index, step in enumerate(payload.get("steps", [])):
        step_type = step["type"]
        start_step = {key: value for key, value in step.items() if key not in {"signature", "content"}}
        if step_type == "thought":
            start_step = {"type": "thought"}
        elif step_type == "model_output":
            start_step = {"type": "model_output"}
        elif step_type == "function_call":
            start_step["arguments"] = {}
        add("step.start", {"index": index, "step": start_step})

        if step_type == "thought" and step.get("signature"):
            add("step.delta", {
                "index": index,
                "delta": {"type": "thought_signature", "signature": step["signature"]},
            })
        elif step_type == "model_output":
            for part in step.get("content", []):
                if part.get("type") == "text":
                    add("step.delta", {
                        "index": index,
                        "delta": {"type": "text", "text": part.get("text", "")},
                    })
        elif step_type == "function_call":
            arguments = step.get("arguments", {})
            if arguments:
                add("step.delta", {
                    "index": index,
                    "delta": {
                        "type": "arguments_delta",
                        "arguments": json.dumps(arguments, separators=(",", ":")),
                    },
                })
        add("step.stop", {"index": index})

    add("interaction.completed", {
        "interaction": {
            "id": payload.get("id"),
            "status": payload.get("status", "completed"),
            "usage": payload.get("usage", {}),
        },
    })
    events.append("event: done\ndata: [DONE]\n\n")
    return "".join(events).encode("utf-8")


class _FakeHTTPResponse:
    def __init__(self, payload_or_bytes):
        if isinstance(payload_or_bytes, dict):
            body = _sse_payload(payload_or_bytes)
        else:
            body = payload_or_bytes
        self._body = io.BytesIO(body)

    def read(self, size=-1):
        return self._body.read(size)

    def readline(self, size=-1):
        return self._body.readline(size)

    def close(self):
        self._body.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _encode_sse_events(events):
    chunks = []
    for event_type, payload in events:
        value = dict(payload)
        value["event_type"] = event_type
        chunks.append(
            f"event: {event_type}\ndata: {json.dumps(value, separators=(',', ':'))}\n\n"
        )
    return "".join(chunks).encode("utf-8")


def _response(steps, *, status="completed", usage=None):
    return {
        "id": "interaction-1",
        "status": status,
        "steps": steps,
        "usage": usage or {
            "total_input_tokens": 20,
            "total_output_tokens": 12,
            "total_thought_tokens": 3,
            "total_tokens": 35,
        },
    }


def _output(text):
    return {
        "type": "model_output",
        "content": [{"type": "text", "text": text}],
    }


def _state_snapshot(model):
    return (
        deepcopy(model._history),
        dict(model._pending_calls),
        model._processed_message_count,
        model._initialized,
    )


class GeminiInteractionsModelTests(unittest.TestCase):
    def _model(self, **kwargs):
        return GeminiInteractionsModel(api_key="test-secret", **kwargs)

    def _tools(self):
        return AgentToolExecutor(AgentSession.synthetic_vehicle_failure_demo()).definitions

    def test_initial_request_is_stateless_and_formats_only_supported_tools(self):
        model = self._model()
        captured = []

        def fake_urlopen(request, timeout):
            captured.append((request, timeout))
            return _FakeHTTPResponse(_response([_output("Ready.")]))

        with patch("src.gemini_interactions_model.urlopen", side_effect=fake_urlopen):
            turn = model.respond((AgentMessage(role="user", content="Check status"),), self._tools())

        self.assertEqual(turn.text, "Ready.")
        request, timeout = captured[0]
        self.assertEqual(request.full_url, "https://generativelanguage.googleapis.com/v1beta/interactions")
        self.assertEqual(timeout, 120.0)
        self.assertEqual(request.get_header("X-goog-api-key"), "test-secret")
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], "gemini-3.8-flash")
        self.assertFalse(body["store"])
        self.assertTrue(body["stream"])
        self.assertEqual(request.get_header("Accept"), "text/event-stream")
        self.assertEqual(body["system_instruction"], DAWR_AGENT_INSTRUCTIONS)
        self.assertNotIn("tool_choice", body)
        self.assertEqual(body["generation_config"], {
            "tool_choice": "auto",
            "max_output_tokens": 2048,
            "thinking_level": "low",
        })
        self.assertEqual(body["input"][0]["type"], "user_input")
        self.assertNotIn("parameters", body["tools"][0])
        self.assertNotIn("parameters", body["tools"][1])
        self.assertNotIn("additionalProperties", json.dumps(body["tools"]))
        self.assertEqual(body["tools"][2]["parameters"]["required"], ["vehicle_code"])

    def test_multiple_text_parts_are_joined_with_real_newlines(self):
        model = self._model()
        response = _response([
            _output("First paragraph."),
            _output("Second paragraph."),
        ])

        with patch(
            "src.gemini_interactions_model.GeminiInteractionsModel._post",
            return_value=response,
        ):
            turn = model.respond(
                (AgentMessage(role="user", content="Explain the result"),),
                self._tools(),
            )

        self.assertEqual(turn.text, "First paragraph.\nSecond paragraph.")

    def test_tool_call_and_stateless_history_replay_preserve_thought_signature(self):
        thought = {"type": "thought", "signature": "opaque-signature"}
        call = {
            "type": "function_call",
            "id": "call-1",
            "name": "get_collection_status",
            "arguments": {},
        }
        responses = [
            _response([thought, call], status="requires_action"),
            _response([_output("There are 18 synthetic jobs.")]),
        ]
        captured = []

        def fake_urlopen(request, timeout):
            captured.append(json.loads(request.data.decode("utf-8")))
            return _FakeHTTPResponse(responses.pop(0))

        model = self._model()
        user = AgentMessage(role="user", content="How many jobs?")
        with patch("src.gemini_interactions_model.urlopen", side_effect=fake_urlopen):
            first = model.respond((user,), self._tools())
            self.assertEqual(first.tool_calls[0].call_id, "call-1")
            second = model.respond((
                user,
                AgentMessage(role="assistant", content="", tool_calls=first.tool_calls),
                AgentMessage(role="tool", content='{"ok":true}', tool_call_id="call-1", tool_name="get_collection_status"),
            ), self._tools())

        self.assertEqual(second.text, "There are 18 synthetic jobs.")
        second_input = captured[1]["input"]
        self.assertEqual(second_input[0]["type"], "user_input")
        self.assertEqual(second_input[1], thought)
        self.assertEqual(second_input[2], call)
        self.assertEqual(second_input[3], {
            "type": "function_result",
            "name": "get_collection_status",
            "call_id": "call-1",
            "result": [{"type": "text", "text": '{"ok":true}'}],
        })
        self.assertFalse(captured[1]["store"])
        self.assertEqual(model.total_usage.input_tokens, 40)
        self.assertEqual(model.total_usage.thinking_tokens, 6)

    def test_streaming_reassembles_partial_function_arguments_and_signature(self):
        model = self._model()
        events = [
            ("interaction.created", {"interaction": {"id": "stream-1", "status": "in_progress"}}),
            ("step.start", {"index": 0, "step": {"type": "thought"}}),
            ("step.delta", {"index": 0, "delta": {"type": "thought_signature", "signature": "opaque-stream-signature"}}),
            ("step.stop", {"index": 0}),
            ("step.start", {"index": 1, "step": {
                "type": "function_call", "id": "stream-call-1",
                "name": "get_collection_status", "arguments": {},
            }}),
            ("step.delta", {"index": 1, "delta": {
                "type": "arguments_delta", "arguments": '{"vehicle_' 
            }}),
            ("step.delta", {"index": 1, "delta": {
                "type": "arguments_delta", "arguments": 'code":"TRUCK-01"}'
            }}),
            ("step.stop", {"index": 1}),
            ("interaction.completed", {"interaction": {
                "id": "stream-1", "status": "requires_action", "usage": {"total_tokens": 9},
            }}),
        ]

        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_encode_sse_events(events)),
        ):
            turn = model.respond((AgentMessage(role="user", content="Check status"),), self._tools())

        self.assertEqual(len(turn.tool_calls), 1)
        self.assertEqual(turn.tool_calls[0].call_id, "stream-call-1")
        self.assertEqual(turn.tool_calls[0].arguments, {"vehicle_code": "TRUCK-01"})
        self.assertEqual(model._history[1], {
            "type": "thought", "signature": "opaque-stream-signature",
        })
        self.assertEqual(model._history[2]["arguments"], {"vehicle_code": "TRUCK-01"})

    def test_stream_joins_text_deltas_and_does_not_require_provider_interaction_id(self):
        model = self._model()
        events = [
            ("interaction.created", {"interaction": {"model": "gemini-3.8-flash"}}),
            ("step.start", {"index": 0, "step": {"type": "model_output"}}),
            ("step.delta", {"index": 0, "delta": {"type": "text", "text": "DAWR "}}),
            ("step.delta", {"index": 0, "delta": {"type": "text", "text": "stream works."}}),
            ("step.stop", {"index": 0}),
            ("interaction.completed", {"interaction": {
                "status": "completed", "usage": {"total_tokens": 4},
            }}),
        ]
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_encode_sse_events(events)),
        ):
            turn = model.respond((AgentMessage(role="user", content="Check"),), self._tools())

        self.assertEqual(turn.text, "DAWR stream works.")
        self.assertEqual(model.total_usage.total_tokens, 4)

    def test_stream_rejects_completion_with_unfinished_step(self):
        model = self._model()
        events = [
            ("interaction.created", {"interaction": {"id": "stream-2"}}),
            ("step.start", {"index": 0, "step": {
                "type": "function_call", "id": "call-1",
                "name": "get_collection_status", "arguments": {},
            }}),
            ("interaction.completed", {"interaction": {
                "id": "stream-2", "status": "requires_action", "usage": {},
            }}),
        ]
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_encode_sse_events(events)),
        ):
            with self.assertRaisesRegex(GeminiInteractionsError, "unfinished steps"):
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())

    def test_stream_rejects_malformed_partial_function_arguments(self):
        model = self._model()
        events = [
            ("interaction.created", {"interaction": {"id": "stream-3"}}),
            ("step.start", {"index": 0, "step": {
                "type": "function_call", "id": "call-1",
                "name": "get_collection_status", "arguments": {},
            }}),
            ("step.delta", {"index": 0, "delta": {
                "type": "arguments_delta", "arguments": '{"unfinished":'
            }}),
            ("step.stop", {"index": 0}),
            ("interaction.completed", {"interaction": {
                "id": "stream-3", "status": "requires_action", "usage": {},
            }}),
        ]
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_encode_sse_events(events)),
        ):
            with self.assertRaisesRegex(GeminiInteractionsError, "invalid function-call JSON"):
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())

    def test_stream_eof_without_completion_is_rejected(self):
        model = self._model()
        events = [
            ("interaction.created", {"interaction": {"id": "stream-4"}}),
            ("step.start", {"index": 0, "step": {"type": "model_output"}}),
            ("step.delta", {"index": 0, "delta": {"type": "text", "text": "partial"}}),
            ("step.stop", {"index": 0}),
        ]
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_encode_sse_events(events)),
        ):
            with self.assertRaisesRegex(GeminiInteractionsError, "without a completion event"):
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())

    def test_stream_response_size_limit_is_enforced(self):
        model = self._model()
        response = _FakeHTTPResponse(b"data: " + (b"x" * (MAX_RESPONSE_BYTES + 10)))
        with self.assertRaisesRegex(GeminiInteractionsError, "response size limit"):
            model._read_sse_response(response)

    def test_stream_read_timeout_is_sanitized_without_retry(self):
        model = self._model()

        class TimeoutResponse(_FakeHTTPResponse):
            def readline(self, size=-1):
                raise TimeoutError("private timeout details")

        response = TimeoutResponse(b"")
        with patch("src.gemini_interactions_model.urlopen", return_value=response) as opener:
            with self.assertRaisesRegex(
                GeminiInteractionsError, r"network or timeout.*TimeoutError"
            ) as caught:
                model.respond((AgentMessage(role="user", content="Check"),), self._tools())

        self.assertEqual(opener.call_count, 1)
        self.assertNotIn("private timeout details", str(caught.exception))
        self.assertTrue(response._body.closed)

    def test_multiple_function_calls_are_parsed_with_unique_ids(self):
        model = self._model()
        payload = _response([
            {"type": "function_call", "id": "c1", "name": "get_collection_status", "arguments": {}},
            {"type": "function_call", "id": "c2", "name": "preview_collection_plan", "arguments": {}},
        ], status="requires_action")
        with patch("src.gemini_interactions_model.urlopen", return_value=_FakeHTTPResponse(payload)):
            turn = model.respond((AgentMessage(role="user", content="Plan"),), self._tools())
        self.assertEqual([call.call_id for call in turn.tool_calls], ["c1", "c2"])

    def test_malformed_or_duplicate_function_calls_are_rejected(self):
        bad_cases = [
            [{"type": "function_call", "name": "get_collection_status", "arguments": {}}],
            [
                {"type": "function_call", "id": "same", "name": "get_collection_status", "arguments": {}},
                {"type": "function_call", "id": "same", "name": "preview_collection_plan", "arguments": {}},
            ],
        ]
        for steps in bad_cases:
            with self.subTest(steps=steps):
                model = self._model()
                with patch(
                    "src.gemini_interactions_model.urlopen",
                    return_value=_FakeHTTPResponse(
                        _response(steps, status="requires_action")
                    ),
                ):
                    with self.assertRaises(GeminiInteractionsError):
                        model.respond(
                            (AgentMessage(role="user", content="Check"),),
                            self._tools(),
                        )
                self.assertEqual(_state_snapshot(model), ([], {}, 0, False))

    def test_mismatched_tool_result_id_or_name_is_rejected(self):
        model = self._model()
        call = {"type": "function_call", "id": "call-1", "name": "get_collection_status", "arguments": {}}
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(
                _response([call], status="requires_action")
            ),
        ):
            first = model.respond(
                (AgentMessage(role="user", content="Check"),), self._tools()
            )
        before = _state_snapshot(model)
        with self.assertRaisesRegex(GeminiInteractionsError, "does not match"):
            model.respond((
                AgentMessage(role="user", content="Check"),
                AgentMessage(role="assistant", content="", tool_calls=first.tool_calls),
                AgentMessage(role="tool", content="{}", tool_call_id="wrong-id", tool_name="get_collection_status"),
            ), self._tools())
        self.assertEqual(_state_snapshot(model), before)

    def test_incomplete_response_is_rejected(self):
        model = self._model()
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_response([], status="incomplete")),
        ):
            with self.assertRaisesRegex(GeminiInteractionsError, "incomplete"):
                model.respond(
                    (AgentMessage(role="user", content="Check"),), self._tools()
                )
        self.assertEqual(_state_snapshot(model), ([], {}, 0, False))

    def test_http_error_is_sanitized(self):
        model = self._model()
        error_body = io.BytesIO(b'{"error":"private response body"}')
        error = HTTPError(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            429, "Rate limited", hdrs=None,
            fp=error_body,
        )
        with patch("src.gemini_interactions_model.urlopen", side_effect=error) as opener:
            with patch("src.gemini_interactions_model.time.sleep") as sleep:
                with self.assertRaisesRegex(GeminiInteractionsError, "HTTP 429") as caught:
                    model.respond((AgentMessage(role="user", content="Check"),), self._tools())
        self.assertEqual(opener.call_count, 1)
        self.assertTrue(error_body.closed)
        sleep.assert_not_called()
        self.assertNotIn("test-secret", str(caught.exception))
        self.assertNotIn("private response body", str(caught.exception))

    def test_http_503_retries_with_exponential_backoff_and_succeeds(self):
        model = self._model()
        url = "https://generativelanguage.googleapis.com/v1beta/interactions"

        error_bodies = []

        def unavailable():
            body = io.BytesIO(b"private")
            error_bodies.append(body)
            return HTTPError(url, 503, "Unavailable", hdrs=None, fp=body)

        success = _FakeHTTPResponse(_response([_output("Recovered after retry.")]))
        with patch(
            "src.gemini_interactions_model.urlopen",
            side_effect=[unavailable(), unavailable(), success],
        ) as opener:
            with patch("src.gemini_interactions_model.time.sleep") as sleep:
                with patch(
                    "src.gemini_interactions_model.random.uniform",
                    side_effect=lambda low, high: high,
                ) as jitter:
                    turn = model.respond((AgentMessage(role="user", content="Check"),), self._tools())

        self.assertEqual(turn.text, "Recovered after retry.")
        self.assertTrue(all(body.closed for body in error_bodies))
        self.assertEqual(opener.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(2.0), call(4.0)])
        self.assertEqual(jitter.call_args_list, [call(1.0, 2.0), call(2.0, 4.0)])
        request_bodies = [item.args[0].data for item in opener.call_args_list]
        self.assertEqual(request_bodies[0], request_bodies[1])
        self.assertEqual(request_bodies[1], request_bodies[2])

    def test_http_503_backoff_respects_google_minimum_retry_interval(self):
        model = self._model()
        url = "https://generativelanguage.googleapis.com/v1beta/interactions"

        def unavailable():
            return HTTPError(url, 503, "Unavailable", hdrs=None, fp=io.BytesIO(b"private"))

        success = _FakeHTTPResponse(_response([_output("Recovered.")]))
        with patch(
            "src.gemini_interactions_model.urlopen",
            side_effect=[unavailable(), unavailable(), success],
        ):
            with patch("src.gemini_interactions_model.time.sleep") as sleep:
                with patch(
                    "src.gemini_interactions_model.random.uniform",
                    side_effect=lambda low, high: low,
                ) as jitter:
                    turn = model.respond(
                        (AgentMessage(role="user", content="Check"),),
                        self._tools(),
                    )

        self.assertEqual(turn.text, "Recovered.")
        self.assertEqual(jitter.call_args_list, [call(1.0, 2.0), call(2.0, 4.0)])
        self.assertEqual(sleep.call_args_list, [call(1.0), call(2.0)])

    def test_http_503_retry_budget_is_bounded(self):
        model = self._model()
        url = "https://generativelanguage.googleapis.com/v1beta/interactions"

        error_bodies = []

        def unavailable():
            body = io.BytesIO(b"private")
            error_bodies.append(body)
            return HTTPError(url, 503, "Unavailable", hdrs=None, fp=body)

        with patch(
            "src.gemini_interactions_model.urlopen",
            side_effect=[unavailable(), unavailable(), unavailable()],
        ) as opener:
            with patch("src.gemini_interactions_model.time.sleep") as sleep:
                with patch("src.gemini_interactions_model.random.uniform", return_value=0.5):
                    with self.assertRaisesRegex(
                        GeminiInteractionsError, r"HTTP 503 after 3 attempt\(s\)"
                    ):
                        model.respond((AgentMessage(role="user", content="Check"),), self._tools())

        self.assertEqual(opener.call_count, 3)
        self.assertTrue(all(body.closed for body in error_bodies))
        self.assertEqual(sleep.call_count, 2)

    def test_network_error_is_sanitized_without_retry(self):
        model = self._model()
        with patch(
            "src.gemini_interactions_model.urlopen",
            side_effect=URLError("private detail"),
        ) as opener:
            with patch("src.gemini_interactions_model.time.sleep") as sleep:
                with self.assertRaisesRegex(GeminiInteractionsError, r"network or timeout.*URLError") as caught:
                    model.respond((AgentMessage(role="user", content="Check"),), self._tools())
        self.assertNotIn("private detail", str(caught.exception))
        self.assertEqual(opener.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(_state_snapshot(model), ([], {}, 0, False))

    def test_tool_history_update_is_transactional_for_multiple_pending_calls(self):
        model = self._model()
        first_payload = _response([
            {"type": "function_call", "id": "c1", "name": "get_collection_status", "arguments": {}},
            {"type": "function_call", "id": "c2", "name": "preview_collection_plan", "arguments": {}},
        ], status="requires_action")
        user = AgentMessage(role="user", content="Plan")
        with patch("src.gemini_interactions_model.urlopen", return_value=_FakeHTTPResponse(first_payload)):
            first = model.respond((user,), self._tools())

        before = _state_snapshot(model)
        assistant = AgentMessage(role="assistant", content="", tool_calls=first.tool_calls)
        first_result = AgentMessage(
            role="tool", content='{"ok":true}', tool_call_id="c1",
            tool_name="get_collection_status",
        )
        invalid_second = AgentMessage(
            role="tool", content='{"ok":true}', tool_call_id="c2",
            tool_name="wrong_tool",
        )
        with self.assertRaisesRegex(GeminiInteractionsError, "does not match"):
            model.respond((user, assistant, first_result, invalid_second), self._tools())
        self.assertEqual(_state_snapshot(model), before)

        valid_second = AgentMessage(
            role="tool", content='{"ok":true}', tool_call_id="c2",
            tool_name="preview_collection_plan",
        )
        captured = []
        def fake_urlopen(request, timeout):
            captured.append(json.loads(request.data.decode("utf-8")))
            return _FakeHTTPResponse(_response([_output("Both results received.")]))
        with patch("src.gemini_interactions_model.urlopen", side_effect=fake_urlopen):
            final = model.respond((user, assistant, first_result, valid_second), self._tools())

        self.assertEqual(final.text, "Both results received.")
        replayed = [
            item for item in captured[0]["input"]
            if item.get("type") == "function_result"
        ]
        self.assertEqual([item["call_id"] for item in replayed], ["c1", "c2"])
        self.assertEqual(len(replayed), 2)

    def test_failed_followup_provider_turn_preserves_state_and_allows_retry(self):
        model = self._model()
        user = AgentMessage(role="user", content="Check")
        call_step = {
            "type": "function_call", "id": "call-1",
            "name": "get_collection_status", "arguments": {},
        }
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_response([call_step], status="requires_action")),
        ):
            first = model.respond((user,), self._tools())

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
            "src.gemini_interactions_model.urlopen",
            side_effect=URLError("private transport detail"),
        ):
            with self.assertRaisesRegex(GeminiInteractionsError, "network or timeout"):
                model.respond(followup, self._tools())
        self.assertEqual(_state_snapshot(model), before)

        duplicate_steps = [
            {"type": "function_call", "id": "dup", "name": "get_collection_status", "arguments": {}},
            {"type": "function_call", "id": "dup", "name": "preview_collection_plan", "arguments": {}},
        ]
        with patch(
            "src.gemini_interactions_model.urlopen",
            return_value=_FakeHTTPResponse(_response(duplicate_steps, status="requires_action")),
        ):
            with self.assertRaisesRegex(GeminiInteractionsError, "malformed function call"):
                model.respond(followup, self._tools())
        self.assertEqual(_state_snapshot(model), before)

        captured = []
        def retry_urlopen(request, timeout):
            captured.append(json.loads(request.data.decode("utf-8")))
            return _FakeHTTPResponse(_response([_output("Recovered safely.")]))
        with patch("src.gemini_interactions_model.urlopen", side_effect=retry_urlopen):
            final = model.respond(followup, self._tools())

        self.assertEqual(final.text, "Recovered safely.")
        replayed = [
            item for item in captured[0]["input"]
            if item.get("type") == "function_result"
        ]
        self.assertEqual([item["call_id"] for item in replayed], ["call-1"])
        self.assertEqual(len(replayed), 1)

    def test_request_size_limit_is_enforced_before_network_call(self):
        model = self._model()
        with patch("src.gemini_interactions_model.urlopen") as opener:
            with self.assertRaisesRegex(GeminiInteractionsError, "size limit"):
                model.respond((AgentMessage(role="user", content="x" * 1_100_000),), self._tools())
        opener.assert_not_called()

    def test_configuration_and_runtime_tool_execution(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "GEMINI_API_KEY"):
                GeminiInteractionsModel()
        with self.assertRaisesRegex(ValueError, "thinking_level"):
            self._model(thinking_level="extreme")
        with self.assertRaisesRegex(ValueError, "max_output_tokens"):
            self._model(max_output_tokens=1)

        responses = [
            _response([{
                "type": "function_call", "id": "call-status",
                "name": "get_collection_status", "arguments": {},
            }], status="requires_action"),
            _response([_output("The synthetic scenario contains 18 jobs.")]),
        ]
        def fake_urlopen(request, timeout):
            return _FakeHTTPResponse(responses.pop(0))
        session = AgentSession.synthetic_vehicle_failure_demo()
        executor = AgentToolExecutor(session)
        model = self._model()
        with patch("src.gemini_interactions_model.urlopen", side_effect=fake_urlopen):
            result = AgentRuntime(executor).run_turn("How many jobs?", model)
        self.assertEqual(result.final_text, "The synthetic scenario contains 18 jobs.")
        self.assertEqual(len(result.tool_results), 1)
        self.assertTrue(result.tool_results[0].ok)
        self.assertEqual(result.tool_results[0].output["job_count"], 18)
        self.assertEqual([item.tool_name for item in session.audit], ["get_collection_status"])
        self.assertFalse(result.tool_results[0].output["execution_authorized"])
