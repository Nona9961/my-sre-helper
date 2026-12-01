"""AgentScope 工具会话的最小协议，隔离诊断运行时与评测实现。"""

from typing import Protocol

from agentscope.tool import Toolkit

from sre_helper.diagnosis.domain.evidence import Evidence


class ToolkitSession(Protocol):
    """一次工具会话：提供 Toolkit 与本次产生的证据。"""

    def toolkit(self) -> Toolkit:
        """返回可注入 Agent 的 Toolkit。"""
        ...

    def evidence(self) -> tuple[Evidence, ...]:
        """返回本次会话产生的证据。"""
        ...

    def tool_call_count(self) -> int:
        """返回本次会话累计工具调用数。"""
        ...
