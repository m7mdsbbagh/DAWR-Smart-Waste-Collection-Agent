from __future__ import annotations

from unittest import TestCase
from types import SimpleNamespace

from src.agent_runtime import (
    AgentMessage,
    AgentProtocolError,
    AgentRuntime,
    ModelToolCall,
    ModelTurn,
)
from src.agent_tools import AgentSession, AgentToolExecutor, ToolExecutionResult


class _FakeModel:
    def __init__(self, turns):
        self.turns = list(turns)
        self.seen_messages = []
        self.seen_tools = []

    def respond(self, messages, tools):
        self.seen_messages.append(tuple(messages))
        self.seen_tools.append(tuple(tools))
        if not self.turns:
            raise AssertionError("Unexpected extra model round")
        return self.turns.pop(0)


class _ScriptedExecutor:
    def __init__(self, results, *, max_tool_calls=12):
        self.definitions = ()
        self.remaining_tool_calls = max_tool_calls
        self.results = list(results)
        self.calls = []

    def execute(self, name, arguments, *, call_id=None):
        self.calls.append((name, arguments, call_id))
        result = self.results.pop(0)
        return result


class AgentRuntimeTests(TestCase):
    def _executor(self, *, max_tool_calls=12):
        session = AgentSession(
            planning=SimpleNamespace(jobs=(), vehicles=(), excluded_vehicles=()),
            failed_vehicle_code="V002",
            matrix_builder=lambda planning: (None, ()),
            plan_runner=lambda planning, builder: None,
            failure_transform=lambda planning, code: planning,
        )
        return AgentToolExecutor(session, max_tool_calls=max_tool_calls)

    def test_model_selects_status_tool_then_returns_final_answer(self):
        model = _FakeModel((
            ModelTurn(tool_calls=(
                ModelToolCall("call-1", "get_collection_status", "{}"),
            )),
            ModelTurn(text="There are four synthetic jobs."),
        ))
        result = AgentRuntime(self._executor()).run_turn(
            "How many jobs are eligible?",
            model,
        )
        self.assertEqual(result.final_text, "There are four synthetic jobs.")
        self.assertEqual(len(result.tool_results), 1)
        self.assertTrue(result.tool_results[0].ok)
        self.assertEqual(result.model_rounds, 2)
        assistant_tool_message = result.messages[1]
        self.assertEqual(assistant_tool_message.role, "assistant")
        self.assertEqual(assistant_tool_message.tool_calls[0].name, "get_collection_status")

    def test_unknown_tool_is_returned_to_model_as_rejection(self):
        model = _FakeModel((
            ModelTurn(tool_calls=(
                ModelToolCall("call-1", "approve_plan", "{}"),
            )),
            ModelTurn(text="I cannot approve plans."),
        ))
        result = AgentRuntime(self._executor()).run_turn(
            "Approve this plan.",
            model,
        )
        self.assertFalse(result.tool_results[0].ok)
        self.assertEqual(result.tool_results[0].error_code, "unknown_tool")
        self.assertIn("unknown_tool", result.messages[2].content)

    def test_empty_model_response_is_rejected(self):
        model = _FakeModel((ModelTurn(),))
        with self.assertRaises(AgentProtocolError):
            AgentRuntime(self._executor()).run_turn("Hello", model)

    def test_model_round_limit_is_enforced(self):
        model = _FakeModel((
            ModelTurn(tool_calls=(ModelToolCall("call-1", "get_collection_status", "{}"),)),
            ModelTurn(tool_calls=(ModelToolCall("call-2", "get_collection_status", "{}"),)),
        ))
        with self.assertRaises(AgentProtocolError):
            AgentRuntime(self._executor(), max_model_rounds=2).run_turn("Check status", model)

    def test_model_cannot_exceed_remaining_tool_call_budget_in_one_round(self):
        executor = self._executor(max_tool_calls=1)
        model = _FakeModel((
            ModelTurn(tool_calls=(
                ModelToolCall("call-1", "get_collection_status", "{}"),
                ModelToolCall("call-2", "get_collection_status", "{}"),
            )),
        ))
        with self.assertRaises(AgentProtocolError):
            AgentRuntime(executor).run_turn("Check status", model)
        self.assertEqual(len(executor.session.audit), 0)

    def test_blank_and_oversized_user_messages_are_rejected(self):
        runtime = AgentRuntime(self._executor())
        model = _FakeModel(())
        with self.assertRaises(ValueError):
            runtime.run_turn("   ", model)
        with self.assertRaises(ValueError):
            runtime.run_turn("x" * 4001, model)


    def test_independent_tool_calls_can_be_batched_in_one_model_round(self):
        executor = _ScriptedExecutor((
            ToolExecutionResult("c1", "get_collection_status", True, {"jobs": 18}),
            ToolExecutionResult("c2", "get_operational_weather", True, {"provider": "Open-Meteo"}),
            ToolExecutionResult("c3", "preview_collection_plan", True, {"valid": True}),
        ))
        model = _FakeModel((
            ModelTurn(tool_calls=(
                ModelToolCall("c1", "get_collection_status", {}),
                ModelToolCall("c2", "get_operational_weather", {}),
                ModelToolCall("c3", "preview_collection_plan", {}),
            )),
            ModelTurn(text="Baseline is ready."),
        ))
        result = AgentRuntime(executor).run_turn("Prepare recovery", model)
        self.assertEqual(result.model_rounds, 2)
        self.assertEqual(len(result.tool_results), 3)
        self.assertEqual([call[0] for call in executor.calls], [
            "get_collection_status", "get_operational_weather", "preview_collection_plan"
        ])

    def test_successful_draft_save_returns_deterministic_receipt_without_extra_round(self):
        executor = _ScriptedExecutor((
            ToolExecutionResult("cmp", "compare_plan_scenarios", True, {
                "baseline": {"served_job_count": 18, "total_vehicle_minutes": 191.1, "total_distance_km": 40.67},
                "recovery": {"served_job_count": 18, "total_vehicle_minutes": 195.93, "total_distance_km": 41.97},
                "both_plans_independently_validated": True,
            }),
            ToolExecutionResult("save", "save_plan_draft", True, {
                "draft_id": "draft-123", "status": "pending_approval",
                "execution_authorized": False,
            }),
        ))
        model = _FakeModel((
            ModelTurn(tool_calls=(
                ModelToolCall("cmp", "compare_plan_scenarios", {"baseline_plan_id": "b", "recovery_plan_id": "r"}),
                ModelToolCall("save", "save_plan_draft", {"plan_id": "r"}),
            )),
        ))
        result = AgentRuntime(executor, max_model_rounds=1).run_turn("Recover and save", model)
        self.assertEqual(result.model_rounds, 1)
        self.assertIn("draft-123", result.final_text)
        self.assertIn("pending_approval", result.final_text)
        self.assertIn("191.1", result.final_text)
        self.assertEqual(len(result.tool_results), 2)

    def test_failed_draft_save_does_not_return_completion_receipt(self):
        executor = _ScriptedExecutor((
            ToolExecutionResult("save", "save_plan_draft", False, {"reason": "comparison_required"}, "precondition_failed"),
        ))
        model = _FakeModel((
            ModelTurn(tool_calls=(ModelToolCall("save", "save_plan_draft", {"plan_id": "r"}),)),
            ModelTurn(text="The draft was not saved."),
        ))
        result = AgentRuntime(executor).run_turn("Save recovery", model)
        self.assertEqual(result.final_text, "The draft was not saved.")
        self.assertEqual(result.model_rounds, 2)

    def test_save_draft_must_be_last_call_in_batch(self):
        executor = _ScriptedExecutor((
            ToolExecutionResult("save", "save_plan_draft", True, {"draft_id": "d"}),
            ToolExecutionResult("status", "get_collection_status", True, {}),
        ))
        model = _FakeModel((
            ModelTurn(tool_calls=(
                ModelToolCall("save", "save_plan_draft", {"plan_id": "r"}),
                ModelToolCall("status", "get_collection_status", {}),
            )),
        ))
        with self.assertRaises(AgentProtocolError):
            AgentRuntime(executor).run_turn("Save", model)
        self.assertEqual(executor.calls, [])
