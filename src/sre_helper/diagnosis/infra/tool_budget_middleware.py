"""工具调用预算中间件：在推理前收口，而不是拦截工具结果。"""

import logging
from collections.abc import AsyncGenerator, Callable
from typing import Any

from agentscope.agent import Agent
from agentscope.agent._structured_output_tool import _GenerateStructuredOutput
from agentscope.message import AssistantMsg, HintBlock
from agentscope.middleware import MiddlewareBase
from agentscope.tool import ToolChoice

from sre_helper.diagnosis.application.budget import InvestigationBudget

logger = logging.getLogger(__name__)

_BUDGET_HINT = (
    "<system-reminder>工具预算已耗尽，必须立即停止调用任何工具，"
    "直接输出最终结论。</system-reminder>"
)

_INTERNAL_TOOL_NAMES = {"GenerateStructuredOutput", "CompressContext"}

_STRUCTURED_OUTPUT_HINT = (
    "<system-reminder>工具预算已耗尽，必须立即调用 '{tool_name}' "
    "输出最终结构化结果，不要再调用其他工具。</system-reminder>"
)


class ToolCallBudgetMiddleware(MiddlewareBase):
    """统计工具调用，并在预算耗尽后的下一次推理禁止继续调工具。"""

    def __init__(
        self,
        budget: InvestigationBudget,
        max_session_calls: int | None = None,
    ) -> None:
        """保存共享预算与可选的会话调用上限。"""
        if budget is None:
            raise ValueError("调查预算不能为空")
        if max_session_calls is not None and max_session_calls <= 0:
            raise ValueError("会话工具调用上限必须大于 0")
        self._budget = budget
        self._max_session_calls = max_session_calls
        self._session_calls = 0

    async def on_acting(
        self,
        agent: Agent,
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[Any]],
    ) -> AsyncGenerator[Any]:
        """执行工具并计数；预算的强制收口放在 on_reasoning。"""
        tool_call = input_kwargs.get("tool_call")
        tool_name = getattr(tool_call, "name", "unknown")
        if tool_name in _INTERNAL_TOOL_NAMES:
            async for chunk in next_handler(**input_kwargs):
                yield chunk
            return
        self._session_calls += 1
        self._budget.record_tool_call()
        logger.info(
            "工具预算计数：tool=%s，session=%d，total=%d",
            tool_name,
            self._session_calls,
            self._budget.tool_calls(),
        )
        async for chunk in next_handler(**input_kwargs):
            yield chunk

    async def on_reasoning(
        self,
        agent: Agent,
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[Any]],
    ) -> AsyncGenerator[Any]:
        """预算耗尽时禁止下一轮工具调用，让模型直接输出最终 JSON。"""
        session_exhausted = (
            self._max_session_calls is not None
            and self._session_calls >= self._max_session_calls
        )
        if self._budget.exhausted() or session_exhausted:
            logger.warning(
                "预算耗尽，禁止下一轮工具调用：session=%d，total=%d，原因=%s",
                self._session_calls,
                self._budget.tool_calls(),
                "会话预算" if session_exhausted else "调查预算",
            )
            reply_context = agent.state.reply_context
            structured_output_pending = (
                reply_context.structured_schema is not None
                and reply_context.structured_output is None
            )
            tool_name = _GenerateStructuredOutput.name
            hint_block = HintBlock(
                hint=(
                    _STRUCTURED_OUTPUT_HINT.format(tool_name=tool_name)
                    if structured_output_pending
                    else _BUDGET_HINT
                ),
                source="sre-tool-budget",
            )
            if (
                len(agent.state.context) > 0
                and agent.state.context[-1].role == "assistant"
                and agent.state.context[-1].name == agent.name
                and agent.state.context[-1].id == agent.state.reply_id
            ):
                agent.state.context[-1].content.append(hint_block)
            else:
                agent.state.context.append(
                    AssistantMsg(
                        id=agent.state.reply_id,
                        name=agent.name,
                        content=[hint_block],
                    )
                )
            if structured_output_pending:
                current_choice = input_kwargs.get("tool_choice")
                forced = getattr(current_choice, "mode", None) == tool_name
                input_kwargs["tool_choice"] = ToolChoice(
                    mode=tool_name if forced else "auto",
                    tools=[tool_name],
                )
            else:
                input_kwargs["tool_choice"] = ToolChoice(mode="none")
        async for event in next_handler(**input_kwargs):
            yield event
