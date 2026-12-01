"""基于 AgentScope 的假设验证器。"""

import json
import logging
import time
from collections.abc import AsyncGenerator, Callable
from typing import Any

from agentscope.agent import Agent
from agentscope.message import TextBlock, ToolResultState, UserMsg
from agentscope.middleware import MiddlewareBase
from agentscope.model import DeepSeekChatModel
from agentscope.tool import Toolkit, ToolResponse

from sre_helper.diagnosis.application.verification_contracts import (
    HypothesisVerificationRequest,
    HypothesisVerificationResult,
)
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.falsification_query import FalsificationQuery
from sre_helper.diagnosis.domain.hypothesis import Hypothesis, HypothesisStatus
from sre_helper.diagnosis.infra.prompts import (
    HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT,
    TOOL_HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT,
    build_hypothesis_verification_prompt,
    build_tool_hypothesis_verification_prompt,
)
from sre_helper.diagnosis.infra.rcaeval_tools import RCAEvalAgentToolkit
from sre_helper.diagnosis.infra.tool_budget_middleware import (
    ToolCallBudgetMiddleware,
)
from sre_helper.diagnosis.infra.verification_schemas import (
    HypothesisVerificationSchema,
)

logger = logging.getLogger(__name__)


class _FirstFalsificationQueryMiddleware(MiddlewareBase):
    """拦截验证会话首条工具调用，强制先执行最快否证查询。"""

    def __init__(self, expected: FalsificationQuery) -> None:
        """保存期望查询，并标记尚未执行。"""
        self._expected = expected
        self._matched = False

    async def on_acting(
        self,
        agent: Agent,
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[Any]],
    ) -> AsyncGenerator[Any]:
        """首条调用不匹配时返回结果，阻止其执行。"""
        if not self._matched:
            tool_call = input_kwargs.get("tool_call")
            name = getattr(tool_call, "name", "")
            raw_input = getattr(tool_call, "input", "{}")
            arguments = _parse_tool_input(raw_input)
            if not self._expected.matches(name, arguments):
                yield ToolResponse(
                    content=[
                        TextBlock(
                            text=(
                                "首条工具调用必须执行最快否证查询: "
                                f"{self._expected.render()}"
                            )
                        )
                    ],
                    state=ToolResultState.SUCCESS,
                )
                return
            self._matched = True
        async for chunk in next_handler(**input_kwargs):
            yield chunk


class _HypothesisScopeGuard(MiddlewareBase):
    """限制补采范围：只允许假设涉及实体与证据时间窗内的查询。"""

    def __init__(self, hypothesis: Hypothesis) -> None:
        """保存假设锚点实体与证据时间窗。"""
        entity = hypothesis.source_anomaly().possibly_affected_entity()
        self._entity_name = entity.name()
        self._entity_id = entity.object_id()
        window = hypothesis.source_anomaly().time_window()
        self._start = int(window.start.timestamp())
        self._end = int(window.end.timestamp()) if window.end is not None else None
        self._first_call = True

    async def on_acting(
        self,
        agent: Agent,
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[Any]],
    ) -> AsyncGenerator[Any]:
        """首条否证查询放行；其余补采调用校验实体与时间窗。"""
        tool_call = input_kwargs.get("tool_call")
        name = getattr(tool_call, "name", "")
        arguments = _parse_tool_input(getattr(tool_call, "input", "{}"))
        if self._first_call:
            self._first_call = False
        else:
            error = self._scope_error(name, arguments)
            if error is not None:
                yield ToolResponse(
                    content=[TextBlock(text=error)],
                    state=ToolResultState.SUCCESS,
                )
                return
        async for chunk in next_handler(**input_kwargs):
            yield chunk

    def _scope_error(self, name: str, arguments: dict[str, object]) -> str | None:
        """返回越界原因；合法调用返回 None。"""
        if name not in {"get_metric", "search_logs", "trace_summary"}:
            return None
        service = arguments.get("service")
        if name in {"search_logs", "trace_summary"} and service is None:
            return f"补采必须指定假设实体的 service: {self._entity_name}"
        if service is not None:
            text = str(service).strip()
            if text not in {self._entity_name, self._entity_id}:
                return f"补采服务必须属于假设实体: {self._entity_name}"
        if name == "get_metric":
            metric = arguments.get("name")
            if metric is not None and not str(metric).startswith(
                f"{self._entity_name}_"
            ):
                return f"补采指标必须属于假设实体: {self._entity_name}"
        start = arguments.get("start")
        end = arguments.get("end")
        try:
            start_value = int(str(start)) if start is not None else None
            end_value = int(str(end)) if end is not None else None
        except TypeError, ValueError:
            return "补采时间必须是整数 epoch 秒"
        if start_value is not None and start_value < self._start:
            return "补采时间窗不能早于假设证据时间窗"
        if end_value is not None and self._end is not None and end_value > self._end:
            return "补采时间窗不能晚于假设证据时间窗"
        return None


class AgentScopeHypothesisVerifier:
    """基于 AgentScope 独立会话的假设验证器。"""

    def __init__(
        self,
        model: DeepSeekChatModel,
        system_prompt: str | None = None,
        toolkit: Toolkit | None = None,
        evidence_provider: Callable[[], tuple[Evidence, ...]] | None = None,
        tool_call_counter: Callable[[], int] | None = None,
        session_factory: Callable[[], RCAEvalAgentToolkit] | None = None,
    ) -> None:
        """初始化假设验证器。"""
        if model is None:
            raise ValueError("DeepSeek 模型不能为空")
        if system_prompt is None:
            system_prompt = (
                TOOL_HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT
                if toolkit is not None or session_factory is not None
                else HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT
            )
        if not system_prompt or not system_prompt.strip():
            raise ValueError("系统提示词不能为空")
        self._model = model
        self._system_prompt = system_prompt
        self._toolkit = toolkit
        self._evidence_provider = evidence_provider
        self._tool_call_counter = tool_call_counter
        self._session_factory = session_factory

    async def verify(
        self, request: HypothesisVerificationRequest
    ) -> HypothesisVerificationResult:
        """为一条假设创建独立会话并返回结构化验证结果。"""
        if request is None:
            raise ValueError("假设验证请求不能为空")

        # 每次验证都新建 Agent，确保假设之间不共享会话上下文
        query = request.hypothesis.fastest_falsification_query()
        middlewares: list[MiddlewareBase] = []
        if query is not None:
            middlewares.append(_FirstFalsificationQueryMiddleware(query))
        middlewares.append(_HypothesisScopeGuard(request.hypothesis))
        if request.budget is not None:
            middlewares.append(
                ToolCallBudgetMiddleware(
                    request.budget,
                    max_session_calls=request.remaining_falsification_queries,
                )
            )
        session = self._session_factory() if self._session_factory is not None else None
        toolkit = session.toolkit() if session is not None else self._toolkit
        agent = Agent(
            name="hypothesis-verification",
            system_prompt=self._system_prompt,
            model=self._model,
            toolkit=toolkit,
            middlewares=middlewares or None,
        )
        prompt_text = (
            build_tool_hypothesis_verification_prompt(request)
            if toolkit is not None
            else build_hypothesis_verification_prompt(request)
        )
        message = UserMsg(
            name="diagnosis-orchestrator",
            content=prompt_text,
        )
        logger.info(
            "AgentScope 假设验证调用开始：prompt_chars=%d，toolkit=%s",
            len(message.content) if isinstance(message.content, str) else -1,
            toolkit is not None,
        )
        started_at = time.monotonic()
        reply = await agent.reply(
            inputs=message,
            structured_schema=HypothesisVerificationSchema,
        )
        logger.info(
            "AgentScope 假设验证调用结束：耗时=%.2fs，finished_reason=%s，"
            "input_tokens=%s，output_tokens=%s",
            time.monotonic() - started_at,
            reply.finished_reason,
            reply.usage.input_tokens if reply.usage is not None else None,
            reply.usage.output_tokens if reply.usage is not None else None,
        )
        if reply.structured_output is None:
            if "interrupt" in str(reply.finished_reason).lower():
                logger.warning(
                    "假设验证会话被中断，按 inconclusive 处理：finished_reason=%s",
                    reply.finished_reason,
                )
                return HypothesisVerificationResult(
                    status=HypothesisStatus.INCONCLUSIVE,
                    conclusion="验证会话被超时中断，按证据不足处理",
                    evidence_ids=(),
                    reasoning_summary="验证会话中断，未获得结构化验证输出",
                )
            raise RuntimeError(
                f"AI 未返回假设验证结构化输出，finished_reason={reply.finished_reason}"
            )

        schema = HypothesisVerificationSchema.model_validate(reply.structured_output)
        if request.budget is not None:
            request.budget.record_tokens(_usage_tokens(reply.usage))
        collected_evidence = (
            session.evidence()
            if session is not None
            else (
                self._evidence_provider() if self._evidence_provider is not None else ()
            )
        )
        tool_call_count = (
            session.tool_call_count()
            if session is not None
            else (
                self._tool_call_counter() if self._tool_call_counter is not None else 0
            )
        )
        logger.info(
            "AgentScope 假设验证完成：status=%s，evidence=%d，工具调用=%d",
            schema.status,
            len(schema.evidence_ids),
            tool_call_count,
        )
        return HypothesisVerificationResult(
            status=HypothesisStatus(schema.status),
            conclusion=schema.conclusion,
            evidence_ids=tuple(schema.evidence_ids),
            reasoning_summary=schema.reasoning_summary,
            collected_evidence=collected_evidence,
            tool_call_count=tool_call_count,
        )


def _usage_tokens(usage: object | None) -> int:
    """返回一次模型调用的输入与输出 token 总数。"""
    if usage is None:
        return 0
    return int(getattr(usage, "input_tokens", 0) or 0) + int(
        getattr(usage, "output_tokens", 0) or 0
    )


def _parse_tool_input(raw: str) -> dict[str, object]:
    """解析工具调用 JSON 参数；非法输入返回空字典。"""
    try:
        value = json.loads(raw)
    except TypeError, json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}
