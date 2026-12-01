"""基于 AgentScope 的诊断分析代理与 DeepSeek 模型工厂。"""

import logging
import time
from collections.abc import Callable
from pathlib import Path

from agentscope.agent import Agent
from agentscope.credential import DeepSeekCredential
from agentscope.message import UserMsg
from agentscope.middleware import MiddlewareBase
from agentscope.model import DeepSeekChatModel
from agentscope.tool import Toolkit
from pydantic import SecretStr

from sre_helper.diagnosis.application.analysis_contracts import (
    AnalysisRequest,
    AnalysisResult,
    AnalysisStatus,
    AnomalyFinding,
    HypothesisDraft,
)
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.infra.env import load_deepseek_env
from sre_helper.diagnosis.infra.prompts import (
    ANALYSIS_SYSTEM_PROMPT,
    TOOL_ANALYSIS_SYSTEM_PROMPT,
    build_analysis_prompt,
    build_tool_analysis_prompt,
)
from sre_helper.diagnosis.infra.rcaeval_tools import RCAEvalAgentToolkit
from sre_helper.diagnosis.infra.schemas import AnalysisResultSchema
from sre_helper.diagnosis.infra.tool_budget_middleware import (
    ToolCallBudgetMiddleware,
)

logger = logging.getLogger(__name__)


class AgentScopeDiagnosisAgent:
    """基于 AgentScope 单会话的诊断分析代理。"""

    def __init__(
        self,
        model: DeepSeekChatModel,
        system_prompt: str | None = None,
        toolkit: Toolkit | None = None,
        evidence_provider: Callable[[], tuple[Evidence, ...]] | None = None,
        session_factory: Callable[[], RCAEvalAgentToolkit] | None = None,
    ) -> None:
        """初始化诊断分析代理。"""
        if model is None:
            raise ValueError("DeepSeek 模型不能为空")
        if system_prompt is None:
            system_prompt = (
                TOOL_ANALYSIS_SYSTEM_PROMPT
                if toolkit is not None or session_factory is not None
                else ANALYSIS_SYSTEM_PROMPT
            )
        if not system_prompt or not system_prompt.strip():
            raise ValueError("系统提示词不能为空")
        self._model = model
        self._system_prompt = system_prompt
        self._toolkit = toolkit
        self._evidence_provider = evidence_provider
        self._session_factory = session_factory

    async def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        """调用 AgentScope 单会话完成一次结构化分析。"""
        if request is None:
            raise ValueError("分析请求不能为空")

        middlewares: list[MiddlewareBase] | None = (
            [ToolCallBudgetMiddleware(request.budget)]
            if request.budget is not None
            else None
        )
        session = self._session_factory() if self._session_factory is not None else None
        toolkit = session.toolkit() if session is not None else self._toolkit
        agent = Agent(
            name="diagnosis-analysis",
            system_prompt=self._system_prompt,
            model=self._model,
            toolkit=toolkit,
            middlewares=middlewares,
        )
        prompt_text = (
            build_tool_analysis_prompt(request)
            if toolkit is not None
            else build_analysis_prompt(request)
        )
        message = UserMsg(
            name="diagnosis-orchestrator",
            content=prompt_text,
        )
        logger.info(
            "AgentScope 分析调用开始：evidence=%d，prompt_chars=%d，toolkit=%s",
            len(request.evidence),
            len(prompt_text),
            toolkit is not None,
        )
        started_at = time.monotonic()
        reply = await agent.reply(
            inputs=message,
            structured_schema=AnalysisResultSchema,
        )
        logger.info(
            "AgentScope 分析调用结束：耗时=%.2fs，finished_reason=%s，"
            "input_tokens=%s，output_tokens=%s",
            time.monotonic() - started_at,
            reply.finished_reason,
            reply.usage.input_tokens if reply.usage is not None else None,
            reply.usage.output_tokens if reply.usage is not None else None,
        )
        if reply.structured_output is None:
            raise RuntimeError(
                f"AI 未返回结构化输出，finished_reason={reply.finished_reason}"
            )

        schema = AnalysisResultSchema.model_validate(reply.structured_output)
        if request.budget is not None:
            request.budget.record_tokens(_usage_tokens(reply.usage))
        collected_evidence = (
            session.evidence()
            if session is not None
            else (
                self._evidence_provider() if self._evidence_provider is not None else ()
            )
        )
        context_tokens = reply.usage.input_tokens if reply.usage is not None else 0
        raw_data_bytes = _raw_data_bytes(request.evidence)
        logger.info(
            "AgentScope 分析完成：status=%s，anomalies=%d，hypotheses=%d，"
            "工具证据=%d，上下文输入 tokens=%d，原始数据字节=%d",
            schema.status,
            len(schema.anomalies),
            len(schema.hypotheses),
            len(collected_evidence),
            context_tokens,
            raw_data_bytes,
        )
        return _to_analysis_result(
            schema,
            collected_evidence,
            context_tokens=context_tokens,
            raw_data_bytes=raw_data_bytes,
        )


def create_deepseek_chat_model(
    env_path: Path | None = None,
) -> DeepSeekChatModel:
    """从 .env 创建 DeepSeek chat 模型。"""
    env = load_deepseek_env(env_path)
    return DeepSeekChatModel(
        credential=DeepSeekCredential(
            api_key=SecretStr(env.api_key),
            base_url=env.base_url,
        ),
        model=env.model,
    )


def _to_analysis_result(
    schema: AnalysisResultSchema,
    collected_evidence: tuple[Evidence, ...] = (),
    *,
    context_tokens: int = 0,
    raw_data_bytes: int = 0,
) -> AnalysisResult:
    """把 Pydantic 输出转换为应用层契约。"""
    return AnalysisResult(
        status=AnalysisStatus(schema.status),
        anomalies=tuple(
            AnomalyFinding(
                evidence_id=item.evidence_id,
                reason=item.reason,
                confidence=item.confidence,
            )
            for item in schema.anomalies
        ),
        hypotheses=tuple(
            HypothesisDraft(
                statement=item.statement,
                source_anomaly_evidence_id=item.source_anomaly_evidence_id,
                confidence=item.confidence,
                mechanism=item.mechanism,
                expected_evidence=item.expected_evidence,
                falsification_condition=item.falsification_condition,
                fastest_falsification_query=item.fastest_falsification_query,
            )
            for item in schema.hypotheses
        ),
        summary=schema.summary,
        collected_evidence=collected_evidence,
        context_tokens=context_tokens,
        raw_data_bytes=raw_data_bytes,
    )


def _usage_tokens(usage: object | None) -> int:
    """返回一次模型调用的输入与输出 token 总数。"""
    if usage is None:
        return 0
    return int(getattr(usage, "input_tokens", 0) or 0) + int(
        getattr(usage, "output_tokens", 0) or 0
    )


def _raw_data_bytes(evidence: tuple[Evidence, ...]) -> int:
    """汇总证据引用的原始文件体积；无法定位文件时按 0 计。"""
    refs = {item.raw_ref().split("#", 1)[0] for item in evidence}
    total = 0
    for ref in refs:
        path = Path(ref)
        if path.is_file():
            total += path.stat().st_size
    return total
