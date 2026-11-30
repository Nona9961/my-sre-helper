"""调查编排应用服务：推进状态机并串联分析与假设验证。"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sre_helper.diagnosis.application.analysis import AnalysisService
from sre_helper.diagnosis.application.analysis_contracts import AnalysisResult
from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.application.hypothesis_verification import (
    HypothesisVerificationService,
)
from sre_helper.diagnosis.application.verification_contracts import (
    HypothesisVerificationResult,
)
from sre_helper.diagnosis.domain.conclusion import Conclusion
from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.symptom import Symptom

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InvestigationResult:
    """一次完整调查的编排结果。"""

    context: DiagContext
    analysis_result: AnalysisResult
    verification_results: tuple[HypothesisVerificationResult, ...]
    conclusion: Conclusion
    budget_exhausted: bool


class InvestigationOrchestrationService:
    """编排诊断上下文的状态推进、AI 分析与逐假设独立验证。"""

    def __init__(
        self,
        analysis_service: AnalysisService,
        verification_service: HypothesisVerificationService,
        max_tool_calls: int = 15,
        max_duration_seconds: int = 120,
    ) -> None:
        """初始化调查编排服务与调查级预算上限。"""
        if analysis_service is None:
            raise ValueError("分析服务不能为空")
        if verification_service is None:
            raise ValueError("假设验证服务不能为空")
        if max_tool_calls <= 0:
            raise ValueError("总工具调用预算必须大于 0")
        if max_duration_seconds <= 0:
            raise ValueError("总时长预算必须大于 0")
        self._analysis_service = analysis_service
        self._verification_service = verification_service
        self._max_tool_calls = max_tool_calls
        self._max_duration_seconds = max_duration_seconds

    async def investigate(
        self,
        context_id: int,
        symptom: Symptom,
        anchor_evidence_id: str | None = None,
    ) -> InvestigationResult:
        """从症状开始执行一次完整调查并返回编排结果。"""
        context = self._create_context(context_id, symptom)
        budget = InvestigationBudget(
            max_tool_calls=self._max_tool_calls,
            max_duration_seconds=self._max_duration_seconds,
        )
        analysis_result = await self._analysis_service.analyze(
            context,
            anchor_evidence_id=anchor_evidence_id,
            budget=budget,
        )

        verification_results: list[HypothesisVerificationResult] = []
        for hypothesis in context.hypotheses():
            if budget.exhausted():
                logger.warning(
                    "调查预算耗尽，跳过剩余假设：context=%s", context.context_id()
                )
                break
            result = await self._verification_service.verify(hypothesis, budget=budget)
            verification_results.append(result)

        context.conclude(datetime.now(UTC))
        conclusion = context.build_conclusion()
        logger.info(
            "调查完成：context=%s，异常=%d，假设=%d，候选根因=%d，工具调用=%d，"
            "预算耗尽=%s",
            context.context_id(),
            len(context.anomalies()),
            len(context.hypotheses()),
            len(conclusion.root_causes()),
            budget.tool_calls(),
            budget.exhausted(),
        )
        return InvestigationResult(
            context=context,
            analysis_result=analysis_result,
            verification_results=tuple(verification_results),
            conclusion=conclusion,
            budget_exhausted=budget.exhausted(),
        )

    def _create_context(self, context_id: int, symptom: Symptom) -> DiagContext:
        """创建诊断上下文，并按状态机推进到待分析状态。"""
        if context_id <= 0:
            raise ValueError("诊断上下文 ID 必须大于 0")
        if symptom is None:
            raise ValueError("症状不能为空")

        context = DiagContext(
            context_id=context_id,
            symptom=symptom,
            create_time=datetime.now(UTC),
        )
        context.begin_collecting()
        context.begin_analyzing()
        return context
