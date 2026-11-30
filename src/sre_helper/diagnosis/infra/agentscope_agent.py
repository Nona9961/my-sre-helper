"""基于 AgentScope 的诊断分析代理与 DeepSeek 模型工厂。"""

import logging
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
    ) -> None:
        """初始化诊断分析代理。"""
        if model is None:
            raise ValueError("DeepSeek 模型不能为空")
        if system_prompt is None:
            system_prompt = (
                TOOL_ANALYSIS_SYSTEM_PROMPT
                if toolkit is not None
                else ANALYSIS_SYSTEM_PROMPT
            )
        if not system_prompt or not system_prompt.strip():
            raise ValueError("系统提示词不能为空")
        self._model = model
        self._system_prompt = system_prompt
        self._toolkit = toolkit
        self._evidence_provider = evidence_provider

    async def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        """调用 AgentScope 单会话完成一次结构化分析。"""
        if request is None:
            raise ValueError("分析请求不能为空")

        middlewares: list[MiddlewareBase] | None = (
            [ToolCallBudgetMiddleware(request.budget)]
            if request.budget is not None
            else None
        )
        agent = Agent(
            name="diagnosis-analysis",
            system_prompt=self._system_prompt,
            model=self._model,
            toolkit=self._toolkit,
            middlewares=middlewares,
        )
        message = UserMsg(
            name="diagnosis-orchestrator",
            content=(
                build_tool_analysis_prompt(request)
                if self._toolkit is not None
                else build_analysis_prompt(request)
            ),
        )
        reply = await agent.reply(
            inputs=message,
            structured_schema=AnalysisResultSchema,
        )
        if reply.structured_output is None:
            raise RuntimeError(
                f"AI 未返回结构化输出，finished_reason={reply.finished_reason}"
            )

        schema = AnalysisResultSchema.model_validate(reply.structured_output)
        collected_evidence = (
            self._evidence_provider() if self._evidence_provider is not None else ()
        )
        logger.info(
            "AgentScope 分析完成：status=%s，anomalies=%d，hypotheses=%d，工具证据=%d",
            schema.status,
            len(schema.anomalies),
            len(schema.hypotheses),
            len(collected_evidence),
        )
        return _to_analysis_result(schema, collected_evidence)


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
    )
