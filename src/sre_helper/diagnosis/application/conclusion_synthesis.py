"""全局结论合成应用服务。"""

import logging

from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.application.conclusion_contracts import (
    ConclusionSynthesisRequest,
    ConclusionSynthesisResult,
)
from sre_helper.diagnosis.application.ports import ConclusionSynthesizer
from sre_helper.diagnosis.domain.conclusion import RootCauseRanking
from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.hypothesis import Hypothesis, HypothesisStatus

logger = logging.getLogger(__name__)


class ConclusionSynthesisService:
    """在全部假设验证后执行一次全局结论合成，并校验其引用。"""

    def __init__(self, synthesizer: ConclusionSynthesizer) -> None:
        """保存全局结论合成端口。"""
        if synthesizer is None:
            raise ValueError("结论合成器不能为空")
        self._synthesizer = synthesizer

    async def synthesize(
        self,
        context: DiagContext,
        budget: InvestigationBudget | None = None,
    ) -> ConclusionSynthesisResult:
        """综合全部假设的验证状态，返回主根因与候选排序。"""
        if context is None:
            raise ValueError("诊断上下文不能为空")
        hypotheses = context.hypotheses()
        if not any(
            hypothesis.status() is HypothesisStatus.SUPPORTED
            for hypothesis in hypotheses
        ):
            return ConclusionSynthesisResult(
                ranking=RootCauseRanking.empty(),
                summary="没有 supported 假设，证据不足",
            )

        request = ConclusionSynthesisRequest(
            symptom=context.symptom(),
            hypotheses=hypotheses,
            budget=budget,
        )
        result = await self._synthesizer.synthesize(request)
        self._validate_result(result, hypotheses)
        return result

    def _validate_result(
        self,
        result: ConclusionSynthesisResult,
        hypotheses: tuple[Hypothesis, ...],
    ) -> None:
        """校验合成结果只引用 supported 假设且主根因存在。"""
        if result is None or result.ranking is None:
            raise ValueError("结论合成结果不能为空")
        if not result.summary or not result.summary.strip():
            raise ValueError("结论合成摘要不能为空")

        by_id = {hypothesis.hypothesis_id(): hypothesis for hypothesis in hypotheses}
        for rank in result.ranking.ranks():
            hypothesis = by_id.get(rank.hypothesis_id())
            if hypothesis is None:
                raise ValueError(f"结论合成引用了不存在的假设: {rank.hypothesis_id()}")
            if hypothesis.status() is not HypothesisStatus.SUPPORTED:
                raise ValueError(
                    f"结论合成只能排序 supported 假设: {rank.hypothesis_id()}"
                )
        if result.ranking.primary_hypothesis_id() is None:
            raise ValueError("存在 supported 假设时必须指定主根因")
