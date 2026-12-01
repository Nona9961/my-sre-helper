"""假设验证应用服务。"""

import logging
from datetime import UTC, datetime

from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.application.ports import HypothesisVerifier
from sre_helper.diagnosis.application.verification_contracts import (
    HypothesisVerificationRequest,
    HypothesisVerificationResult,
)
from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.hypothesis import HypothesisStatus

logger = logging.getLogger(__name__)


class HypothesisVerificationService:
    """编排单条假设的独立验证会话，并把结果写回假设。"""

    def __init__(self, verifier: HypothesisVerifier) -> None:
        """初始化假设验证服务。"""
        if verifier is None:
            raise ValueError("假设验证器不能为空")
        self._verifier = verifier

    async def verify(
        self,
        context: DiagContext,
        hypothesis_id: str,
        budget: InvestigationBudget | None = None,
    ) -> HypothesisVerificationResult:
        """验证上下文中的一条假设，并通过聚合根收敛其状态。"""
        if context is None:
            raise ValueError("诊断上下文不能为空")
        hypothesis = context.hypothesis(hypothesis_id)
        if hypothesis.status() is not HypothesisStatus.OPEN:
            raise ValueError("只有 open 状态的假设可以验证")

        source_evidence_id = hypothesis.source_anomaly().evidence_id()
        if not hypothesis.is_verifiable():
            result = HypothesisVerificationResult(
                status=HypothesisStatus.INCONCLUSIVE,
                conclusion="假设不可验证：最快否证查询无法解析",
                evidence_ids=(),
                reasoning_summary="缺少可执行的最快否证查询，按规则排除出候选集",
            )
            context.conclude_hypothesis(
                hypothesis_id,
                result.conclusion,
                result.status,
                source_evidence_id,
                datetime.now(UTC),
            )
            logger.info("假设验证跳过：不可验证")
            return result

        if not hypothesis.can_run_falsification_query():
            result = HypothesisVerificationResult(
                status=HypothesisStatus.INCONCLUSIVE,
                conclusion="否证查询预算已耗尽",
                evidence_ids=(),
                reasoning_summary="剩余否证查询次数为 0",
            )
            context.conclude_hypothesis(
                hypothesis_id,
                result.conclusion,
                result.status,
                source_evidence_id,
                datetime.now(UTC),
            )
            logger.info("假设验证跳过：预算耗尽")
            return result

        evidence = _unique_evidence(
            (hypothesis.source_anomaly(), *hypothesis.evidence())
        )
        request = HypothesisVerificationRequest(
            hypothesis=hypothesis,
            evidence=evidence,
            remaining_falsification_queries=(
                hypothesis.remaining_falsification_queries()
            ),
            budget=budget,
        )
        result = await self._verifier.verify(request)
        known_evidence = _unique_evidence(evidence + result.collected_evidence)
        self._validate_result(result, known_evidence)
        self._apply_result(context, hypothesis_id, result, known_evidence)
        logger.info(
            "假设验证完成：status=%s，evidence=%d，工具证据=%d",
            result.status,
            len(result.evidence_ids),
            len(result.collected_evidence),
        )
        return result

    def _validate_result(
        self,
        result: HypothesisVerificationResult,
        evidence: tuple[Evidence, ...],
    ) -> None:
        """校验验证结果的引用与状态。"""
        if result is None:
            raise ValueError("假设验证结果不能为空")
        if result.status not in {
            HypothesisStatus.SUPPORTED,
            HypothesisStatus.REJECTED,
            HypothesisStatus.INCONCLUSIVE,
        }:
            raise ValueError("假设验证结果状态非法")
        if not result.conclusion or not result.conclusion.strip():
            raise ValueError("假设验证结论不能为空")
        if not result.reasoning_summary or not result.reasoning_summary.strip():
            raise ValueError("假设验证理由不能为空")

        evidence_ids = {item.evidence_id() for item in evidence}
        if len(result.evidence_ids) != len(set(result.evidence_ids)):
            raise ValueError("假设验证结果中的证据 ID 不能重复")
        for evidence_id in result.evidence_ids:
            if evidence_id not in evidence_ids:
                raise ValueError(f"假设验证引用了不存在的证据: {evidence_id}")

    def _apply_result(
        self,
        context: DiagContext,
        hypothesis_id: str,
        result: HypothesisVerificationResult,
        evidence: tuple[Evidence, ...],
    ) -> None:
        """把验证证据与状态写回假设；状态变更走聚合根。"""
        hypothesis = context.hypothesis(hypothesis_id)
        evidence_by_id = {item.evidence_id(): item for item in evidence}
        existing_ids = {item.evidence_id() for item in hypothesis.evidence()}
        for collected in result.collected_evidence:
            if collected.evidence_id() not in existing_ids:
                hypothesis.add_evidence(collected)
                existing_ids.add(collected.evidence_id())
        for evidence_id in result.evidence_ids:
            if evidence_id not in existing_ids:
                hypothesis.add_evidence(evidence_by_id[evidence_id])
                existing_ids.add(evidence_id)

        tool_calls = result.tool_call_count or len(result.collected_evidence)
        if tool_calls:
            for _ in range(
                min(tool_calls, hypothesis.remaining_falsification_queries())
            ):
                hypothesis.record_falsification_query()
        elif result.evidence_ids:
            hypothesis.record_falsification_query()

        status_evidence_id = (
            result.evidence_ids[0]
            if result.evidence_ids
            else hypothesis.source_anomaly().evidence_id()
        )
        context.conclude_hypothesis(
            hypothesis_id,
            result.conclusion,
            result.status,
            status_evidence_id,
            datetime.now(UTC),
        )


def _unique_evidence(evidence: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
    """按 evidence_id 去重，保留首次出现的顺序。"""
    seen: set[str] = set()
    result = []
    for item in evidence:
        if item is None:
            raise ValueError("证据不能为空")
        if item.evidence_id() in seen:
            continue
        seen.add(item.evidence_id())
        result.append(item)
    return tuple(result)
