"""Provider-neutral, bounded tool-calling loop for the DAWR Agent Spike.

A concrete Gemini/OpenAI adapter can implement ToolCallingModel later without
changing DAWR's allowlisted tool executor or operational business rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

from src.agent_tools import AgentToolExecutor, ToolDefinition, ToolExecutionResult


MAX_MODEL_ROUNDS = 6
MAX_USER_MESSAGE_CHARS = 4_000


@dataclass(frozen=True, slots=True)
class AgentMessage:
    role: str
    content: str
    tool_call_id: str | None = None
    tool_name: str | None = None
    tool_calls: tuple["ModelToolCall", ...] = ()


@dataclass(frozen=True, slots=True)
class ModelToolCall:
    call_id: str
    name: str
    arguments: str | dict[str, Any]


@dataclass(frozen=True, slots=True)
class ModelTurn:
    text: str = ""
    tool_calls: tuple[ModelToolCall, ...] = ()


class ToolCallingModel(Protocol):
    """Provider adapter contract; model output is never trusted as authority."""

    def respond(
        self,
        messages: Sequence[AgentMessage],
        tools: Sequence[ToolDefinition],
    ) -> ModelTurn:
        ...


@dataclass(frozen=True, slots=True)
class AgentTurnResult:
    final_text: str
    messages: tuple[AgentMessage, ...]
    tool_results: tuple[ToolExecutionResult, ...]
    model_rounds: int


class AgentProtocolError(RuntimeError):
    pass


class AgentRuntime:
    """Run a bounded model/tool loop over the DAWR read-only allowlist."""

    def __init__(
        self,
        executor: AgentToolExecutor,
        *,
        max_model_rounds: int = MAX_MODEL_ROUNDS,
    ) -> None:
        if max_model_rounds < 1:
            raise ValueError("max_model_rounds must be positive")
        self.executor = executor
        self.max_model_rounds = max_model_rounds

    def run_turn(
        self,
        user_message: str,
        model: ToolCallingModel,
    ) -> AgentTurnResult:
        if not isinstance(user_message, str) or not user_message.strip():
            raise ValueError("User message cannot be blank")
        if len(user_message) > MAX_USER_MESSAGE_CHARS:
            raise ValueError("User message exceeds the size limit")

        messages: list[AgentMessage] = [
            AgentMessage(role="user", content=user_message.strip())
        ]
        tool_results: list[ToolExecutionResult] = []

        for round_number in range(1, self.max_model_rounds + 1):
            response = model.respond(
                tuple(messages),
                self.executor.definitions,
            )
            if not isinstance(response, ModelTurn):
                raise AgentProtocolError("Model adapter returned an invalid response type")
            if not isinstance(response.text, str):
                raise AgentProtocolError("Model adapter returned non-text response content")
            if not isinstance(response.tool_calls, tuple):
                raise AgentProtocolError("Model adapter returned invalid tool-call collection")
            if any(not isinstance(call, ModelToolCall) for call in response.tool_calls):
                raise AgentProtocolError("Model adapter returned an invalid tool call")

            if response.tool_calls:
                if len(response.tool_calls) > self.executor.remaining_tool_calls:
                    raise AgentProtocolError(
                        "Model requested more tool calls than the remaining session budget"
                    )
                save_positions = [
                    index for index, call in enumerate(response.tool_calls)
                    if call.name == "save_plan_draft"
                ]
                if save_positions and save_positions[-1] != len(response.tool_calls) - 1:
                    raise AgentProtocolError(
                        "save_plan_draft must be the final tool call in a model turn"
                    )
                messages.append(AgentMessage(
                    role="assistant",
                    content=response.text,
                    tool_calls=response.tool_calls,
                ))
                for call in response.tool_calls:
                    result = self.executor.execute(
                        call.name,
                        call.arguments,
                        call_id=call.call_id,
                    )
                    tool_results.append(result)
                    messages.append(AgentMessage(
                        role="tool",
                        content=_json_result(result),
                        tool_call_id=call.call_id,
                        tool_name=call.name,
                    ))
                    # Saving a validated draft is the terminal side effect of this
                    # bounded workflow. Build the final receipt from trusted tool
                    # outputs instead of spending another provider round merely to
                    # restate a persistence result. The executor/store enforce the
                    # validation and recovery-comparison prerequisites.
                    if call.name == "save_plan_draft" and result.ok:
                        return AgentTurnResult(
                            final_text=_saved_draft_final_text(tool_results),
                            messages=tuple(messages),
                            tool_results=tuple(tool_results),
                            model_rounds=round_number,
                        )
                continue

            if not response.text.strip():
                raise AgentProtocolError(
                    "Model returned neither a final answer nor a tool call"
                )

            messages.append(AgentMessage(role="assistant", content=response.text.strip()))
            return AgentTurnResult(
                final_text=response.text.strip(),
                messages=tuple(messages),
                tool_results=tuple(tool_results),
                model_rounds=round_number,
            )

        raise AgentProtocolError("Agent exceeded the maximum model-round limit")


def _json_result(result: ToolExecutionResult) -> str:
    import json

    return json.dumps(result.as_dict(), ensure_ascii=False, sort_keys=True)


def _saved_draft_final_text(
    tool_results: Sequence[ToolExecutionResult],
) -> str:
    """Create a factual completion receipt after a successful draft save."""
    saved = next(
        item for item in reversed(tool_results)
        if item.tool_name == "save_plan_draft" and item.ok
    )
    output = saved.output
    lines = [
        "تم حفظ مسودة خطة DAWR بنجاح، وهي الآن بانتظار مراجعة المشرف.",
        f"معرّف المسودة: {output.get('draft_id', 'غير متاح')}.",
        f"الحالة: {output.get('status', 'غير محددة')}.",
        "هذه مسودة اصطناعية؛ لا تمنح صلاحية تنفيذ أو إرسال مركبات.",
    ]
    comparison = next(
        (
            item.output for item in reversed(tool_results)
            if item.tool_name == "compare_plan_scenarios" and item.ok
        ),
        None,
    )
    if comparison is not None:
        baseline = comparison.get("baseline", {})
        recovery = comparison.get("recovery", {})
        if baseline and recovery:
            lines.extend([
                "مقارنة الخطة الأساسية والتعافي:",
                (
                    f"المهام المخدومة: {baseline.get('served_job_count', '—')} "
                    f"→ {recovery.get('served_job_count', '—')}.") ,
                (
                    f"زمن المركبات: {baseline.get('total_vehicle_minutes', '—')} "
                    f"→ {recovery.get('total_vehicle_minutes', '—')} دقيقة."),
                (
                    f"المسافة: {baseline.get('total_distance_km', '—')} "
                    f"→ {recovery.get('total_distance_km', '—')} كم."),
                "أفاد مخرج المقارنة بأن الخطتين اجتازتا التحقق المستقل."
                if comparison.get("both_plans_independently_validated") is True
                else "لم يؤكد مخرج المقارنة صلاحية الخطتين معًا.",
            ])
    return "\n".join(lines)
