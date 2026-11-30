"""工具调用预算中间件。"""

from collections.abc import AsyncGenerator, Callable
from typing import Any

from agentscope.agent import Agent
from agentscope.message import TextBlock, ToolResultState
from agentscope.middleware import MiddlewareBase
from agentscope.tool import ToolChunk

from sre_helper.diagnosis.application.budget import (
    BudgetExhaustedError,
    InvestigationBudget,
)


class ToolCallBudgetMiddleware(MiddlewareBase):
    """在工具执行前扣减调查预算；耗尽时拒绝调用。"""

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
        """申请预算后执行工具；预算不足返回错误且不执行。"""
        if (
            self._max_session_calls is not None
            and self._session_calls >= self._max_session_calls
        ):
            yield ToolChunk(
                content=[TextBlock(text="本假设否证查询预算已耗尽，停止取证")],
                state=ToolResultState.ERROR,
            )
            return
        try:
            self._budget.try_acquire_tool_call()
        except BudgetExhaustedError as error:
            yield ToolChunk(
                content=[TextBlock(text=str(error))],
                state=ToolResultState.ERROR,
            )
            return
        self._session_calls += 1
        async for chunk in next_handler(**input_kwargs):
            yield chunk
