"""调查级工具调用与时长预算。"""

from datetime import UTC, datetime


class BudgetExhaustedError(RuntimeError):
    """预算耗尽，禁止继续工具调用。"""


class InvestigationBudget:
    """一次调查共享的工具调用与时长预算。"""

    def __init__(
        self,
        max_tool_calls: int = 15,
        max_duration_seconds: int = 120,
    ) -> None:
        if max_tool_calls <= 0:
            raise ValueError("总工具调用预算必须大于 0")
        if max_duration_seconds <= 0:
            raise ValueError("总时长预算必须大于 0")
        self._max_tool_calls = max_tool_calls
        self._max_duration_seconds = max_duration_seconds
        self._tool_calls = 0
        self._started_at = datetime.now(UTC)

    def try_acquire_tool_call(self) -> None:
        """申请一次工具调用；耗尽时抛出 BudgetExhaustedError。"""
        if self.elapsed_seconds() >= self._max_duration_seconds:
            raise BudgetExhaustedError("调查总时长预算已耗尽，停止取证")
        if self._tool_calls >= self._max_tool_calls:
            raise BudgetExhaustedError("调查总工具调用预算已耗尽，停止取证")
        self._tool_calls += 1

    def record_tool_call(self) -> None:
        """记录一次实际工具调用；不在这里拒绝，由推理前检查统一收口。"""
        self._tool_calls += 1

    def tool_calls(self) -> int:
        """已执行工具调用数。"""
        return self._tool_calls

    def remaining_tool_calls(self) -> int:
        """剩余工具调用数。"""
        return max(self._max_tool_calls - self._tool_calls, 0)

    def elapsed_seconds(self) -> float:
        """本次调查已用时长（秒）。"""
        return (datetime.now(UTC) - self._started_at).total_seconds()

    def exhausted(self) -> bool:
        """预算是否已耗尽。"""
        return (
            self._tool_calls >= self._max_tool_calls
            or self.elapsed_seconds() >= self._max_duration_seconds
        )
