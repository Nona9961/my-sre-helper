"""调查编排应用服务：推进状态机并串联分析与假设验证。"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from sre_helper.diagnosis.application.analysis import AnalysisService
from sre_helper.diagnosis.application.analysis_contracts import (
    AnalysisResult,
    AnalysisStatus,
)
from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.application.conclusion_contracts import (
    ConclusionSynthesisResult,
)
from sre_helper.diagnosis.application.conclusion_synthesis import (
    ConclusionSynthesisService,
)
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
    context_tokens: int = 0
    raw_data_bytes: int = 0
    total_tokens: int = 0
    tool_calls: int = 0
    duration_seconds: float = 0.0
    shared_evidence: tuple[tuple[str, tuple[str, ...]], ...] = ()
    synthesis_fallback: bool = False


class InvestigationOrchestrationService:
    """编排诊断上下文的状态推进、AI 分析与逐假设独立验证。"""

    def __init__(
        self,
        analysis_service: AnalysisService,
        verification_service: HypothesisVerificationService,
        conclusion_synthesis_service: ConclusionSynthesisService | None = None,
        max_tool_calls: int = 45,
        max_duration_seconds: int = 300,
        max_tokens: int = 200_000,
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
        if max_tokens <= 0:
            raise ValueError("总 token 预算必须大于 0")
        self._analysis_service = analysis_service
        self._verification_service = verification_service
        self._conclusion_synthesis_service = conclusion_synthesis_service
        self._max_tool_calls = max_tool_calls
        self._max_duration_seconds = max_duration_seconds
        self._max_tokens = max_tokens

    async def investigate(
        self,
        context_id: int,
        symptom: Symptom,
        anchor_evidence_id: str | None = None,
    ) -> InvestigationResult:
        """从症状开始执行一次完整调查并返回编排结果；超时按预算耗尽收敛。"""
        started_at = time.monotonic()
        context = self._create_context(context_id, symptom)
        budget = InvestigationBudget(
            max_tool_calls=self._max_tool_calls,
            max_duration_seconds=self._max_duration_seconds,
            max_tokens=self._max_tokens,
        )
        logger.info(
            "调查开始：context=%s，症状证据=%d，预算=%d次/%d秒/%d token",
            context_id,
            len(symptom.evidences()),
            self._max_tool_calls,
            self._max_duration_seconds,
            self._max_tokens,
        )

        timed_out = False
        analysis_result = await self._analyze(
            context,
            anchor_evidence_id=anchor_evidence_id,
            budget=budget,
            started_at=started_at,
        )
        if analysis_result is None:
            timed_out = True
            analysis_result = AnalysisResult(
                status=AnalysisStatus.NO_ANOMALY,
                anomalies=(),
                hypotheses=(),
                summary="调查超时，分析阶段未完成",
            )

        verification_results: list[HypothesisVerificationResult] = []
        evidence_hypotheses: dict[str, list[str]] = {}
        for index, hypothesis in enumerate(context.hypotheses(), start=1):
            if timed_out or budget.exhausted():
                logger.warning(
                    "调查停止：context=%s，已完成假设=%d/%d，原因=%s",
                    context.context_id(),
                    index - 1,
                    len(context.hypotheses()),
                    "超时" if timed_out else "预算耗尽",
                )
                break
            result = await self._verify(
                context,
                hypothesis.hypothesis_id(),
                budget=budget,
                started_at=started_at,
                index=index,
                total=len(context.hypotheses()),
            )
            if result is None:
                timed_out = True
                break
            for evidence in result.collected_evidence:
                context.record_evidence(evidence)
            verification_results.append(result)
            for evidence_id in result.evidence_ids:
                statements = evidence_hypotheses.setdefault(evidence_id, [])
                if hypothesis.statement() not in statements:
                    statements.append(hypothesis.statement())

        synthesis_result = await self._synthesize(
            context,
            budget=budget,
            started_at=started_at,
        )
        synthesis_fallback = synthesis_result is None
        shared_evidence = tuple(
            (evidence_id, tuple(statements))
            for evidence_id, statements in evidence_hypotheses.items()
            if len(statements) > 1
        )
        context.conclude(datetime.now(UTC))
        ranking = synthesis_result.ranking if synthesis_result is not None else None
        actions = (
            synthesis_result.recommended_actions
            if synthesis_result is not None
            else None
        )
        conclusion = context.build_conclusion(
            ranking,
            recommended_actions=actions,
        )
        budget_exhausted = timed_out or budget.exhausted()
        elapsed_seconds = time.monotonic() - started_at
        logger.info(
            "调查完成：context=%s，异常=%d，假设=%d，候选根因=%d，工具调用=%d，"
            "token=%d，预算耗尽=%s，总耗时=%.2fs",
            context.context_id(),
            len(context.anomalies()),
            len(context.hypotheses()),
            len(conclusion.root_causes()),
            budget.tool_calls(),
            budget.tokens_used(),
            budget_exhausted,
            elapsed_seconds,
        )
        return InvestigationResult(
            context=context,
            analysis_result=analysis_result,
            verification_results=tuple(verification_results),
            conclusion=conclusion,
            budget_exhausted=budget_exhausted,
            context_tokens=analysis_result.context_tokens,
            raw_data_bytes=analysis_result.raw_data_bytes,
            total_tokens=budget.tokens_used(),
            tool_calls=budget.tool_calls(),
            duration_seconds=elapsed_seconds,
            shared_evidence=shared_evidence,
            synthesis_fallback=synthesis_fallback,
        )

    async def _synthesize(
        self,
        context: DiagContext,
        *,
        budget: InvestigationBudget,
        started_at: float,
    ) -> ConclusionSynthesisResult | None:
        """在全部验证后执行一次全局结论合成；失败时返回 None 走兜底。"""
        if self._conclusion_synthesis_service is None:
            return None
        remaining = self._remaining_seconds(started_at)
        if remaining <= 0 or budget.exhausted():
            logger.warning("全局结论合成跳过：预算或时长已耗尽，使用确定性兜底")
            return None
        try:
            return await asyncio.wait_for(
                self._conclusion_synthesis_service.synthesize(context, budget=budget),
                timeout=remaining,
            )
        except TimeoutError:
            logger.error("全局结论合成超时，使用确定性兜底")
            return None
        except Exception:
            logger.exception("全局结论合成失败，使用确定性兜底")
            return None

    async def _analyze(
        self,
        context: DiagContext,
        *,
        anchor_evidence_id: str | None,
        budget: InvestigationBudget,
        started_at: float,
    ) -> AnalysisResult | None:
        """带硬超时的分析阶段；超时返回 None。"""
        remaining = self._remaining_seconds(started_at)
        if remaining <= 0:
            logger.error(
                "调查超时：分析阶段开始前已耗尽时间，context=%s", context.context_id()
            )
            return None
        logger.info(
            "分析阶段开始：context=%s，锚点=%s，剩余=%.2fs",
            context.context_id(),
            anchor_evidence_id,
            remaining,
        )
        try:
            result = await asyncio.wait_for(
                self._analysis_service.analyze(
                    context,
                    anchor_evidence_id=anchor_evidence_id,
                    budget=budget,
                ),
                timeout=remaining,
            )
        except TimeoutError:
            logger.error(
                "调查超时：分析阶段超过 %.2fs，context=%s",
                time.monotonic() - started_at,
                context.context_id(),
            )
            return None
        logger.info(
            "分析阶段结束：context=%s，耗时=%.2fs，异常=%d，假设=%d",
            context.context_id(),
            time.monotonic() - started_at,
            len(result.anomalies),
            len(result.hypotheses),
        )
        return result

    async def _verify(
        self,
        context: DiagContext,
        hypothesis_id: str,
        *,
        budget: InvestigationBudget,
        started_at: float,
        index: int,
        total: int,
    ) -> HypothesisVerificationResult | None:
        """带硬超时的单条假设验证；超时返回 None。"""
        remaining = self._remaining_seconds(started_at)
        if remaining <= 0:
            logger.error("调查超时：验证阶段开始前已耗尽时间")
            return None
        hypothesis = context.hypothesis(hypothesis_id)
        logger.info(
            "验证阶段开始：第 %d/%d 条假设，剩余=%.2fs，陈述=%s",
            index,
            total,
            remaining,
            hypothesis.statement()[:80],
        )
        try:
            result = await asyncio.wait_for(
                self._verification_service.verify(
                    context, hypothesis_id, budget=budget
                ),
                timeout=remaining,
            )
        except TimeoutError:
            logger.error(
                "调查超时：第 %d/%d 条假设验证超过总时长 %.2fs",
                index,
                total,
                time.monotonic() - started_at,
            )
            return None
        logger.info(
            "验证阶段结束：第 %d/%d 条假设，耗时=%.2fs，状态=%s",
            index,
            total,
            time.monotonic() - started_at,
            result.status.value,
        )
        return result

    def _remaining_seconds(self, started_at: float) -> float:
        """返回距离调查总时长上限的剩余秒数。"""
        return self._max_duration_seconds - (time.monotonic() - started_at)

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
