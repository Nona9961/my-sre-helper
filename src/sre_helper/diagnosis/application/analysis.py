"""诊断分析应用服务：校验 AI 输出并写入诊断上下文。"""

import logging

from sre_helper.diagnosis.application.analysis_contracts import (
    AnalysisRequest,
    AnalysisResult,
    AnalysisStatus,
)
from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.application.ports import DiagnosisAgent
from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.falsification_query import FalsificationQuery
from sre_helper.diagnosis.domain.hypothesis import Hypothesis
from sre_helper.diagnosis.domain.symptom import Symptom

logger = logging.getLogger(__name__)

_DEFAULT_MAX_FALSIFICATION_QUERIES = 3


class AnalysisService:
    """把 AI 分析结果校验并落到诊断上下文。"""

    def __init__(self, agent: DiagnosisAgent, max_hypotheses: int = 4) -> None:
        """初始化分析服务：保存诊断代理与假设数量上限。"""
        if agent is None:
            raise ValueError("诊断代理不能为空")
        if max_hypotheses <= 0:
            raise ValueError("最大假设数必须大于 0")
        self._agent = agent
        self._max_hypotheses = max_hypotheses

    async def analyze(
        self,
        context: DiagContext,
        anchor_evidence_id: str | None = None,
        budget: InvestigationBudget | None = None,
    ) -> AnalysisResult:
        """分析一次诊断上下文，并把异常与假设写入聚合。"""
        if context is None:
            raise ValueError("诊断上下文不能为空")

        symptom = context.symptom()
        input_evidence = _unique_evidence(symptom.evidences())
        anchor = _select_anchor(input_evidence, anchor_evidence_id, symptom)
        request = AnalysisRequest(
            symptom=symptom,
            evidence=input_evidence,
            max_hypotheses=self._max_hypotheses,
            anchor_evidence=anchor,
            budget=budget,
        )
        result = await self._agent.analyze(request)
        ratio_text = (
            f"{result.context_tokens / result.raw_data_bytes:.6f}"
            if result.raw_data_bytes > 0
            else "未知（原始数据体积不可得）"
        )
        logger.info(
            "分析上下文体积：tokens=%d，原始数据字节=%d，token/字节=%s",
            result.context_tokens,
            result.raw_data_bytes,
            ratio_text,
        )
        known_evidence = _unique_evidence(input_evidence + result.collected_evidence)
        self._validate_result(result, request.max_hypotheses, known_evidence)

        for evidence in known_evidence:
            context.record_evidence(evidence)

        if result.status is AnalysisStatus.NO_ANOMALY:
            logger.info("AI 未定位到异常：context=%s", context.context_id())
            return result

        evidence_by_id = {
            evidence.evidence_id(): evidence for evidence in known_evidence
        }
        for finding in result.anomalies:
            evidence = evidence_by_id[finding.evidence_id]
            if any(
                item.evidence_id() == evidence.evidence_id()
                for item in context.anomalies()
            ):
                continue
            context.record_anomaly(evidence)
        for draft in result.hypotheses:
            context.add_hypothesis(
                Hypothesis(
                    hypothesis_id=context.next_hypothesis_id(),
                    statement=draft.statement,
                    source_anomaly=evidence_by_id[draft.source_anomaly_evidence_id],
                    mechanism=draft.mechanism,
                    expected_evidence=draft.expected_evidence,
                    falsification_condition=draft.falsification_condition,
                    fastest_falsification_query=_parse_falsification_query(
                        draft.fastest_falsification_query
                    ),
                    confidence=draft.confidence,
                    max_falsification_queries=_DEFAULT_MAX_FALSIFICATION_QUERIES,
                )
            )

        logger.info(
            "AI 分析完成：context=%s，异常=%d，假设=%d",
            context.context_id(),
            len(result.anomalies),
            len(result.hypotheses),
        )
        return result

    def _validate_result(
        self,
        result: AnalysisResult,
        max_hypotheses: int,
        evidence: tuple[Evidence, ...],
    ) -> None:
        """校验 AI 输出引用完整且符合领域约束。"""
        if result is None:
            raise ValueError("AI 分析结果不能为空")
        if not isinstance(result.status, AnalysisStatus):
            raise ValueError("AI 分析结果状态非法")
        if len(result.hypotheses) > max_hypotheses:
            raise ValueError("AI 生成的假设数量超过上限")
        _require_text(result.summary, "分析摘要")
        if any(item is None for item in result.collected_evidence):
            raise ValueError("工具证据不能为空")

        evidence_ids = [item.evidence_id() for item in evidence]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("输入证据 ID 不能重复")
        evidence_id_set = set(evidence_ids)

        anomaly_ids: set[str] = set()
        for finding in result.anomalies:
            if finding.evidence_id not in evidence_id_set:
                raise ValueError(f"异常引用了不存在的证据: {finding.evidence_id}")
            if finding.evidence_id in anomaly_ids:
                logger.warning("AI 返回重复异常证据，已忽略: %s", finding.evidence_id)
                continue
            _require_text(finding.reason, "异常理由")
            if not 0 <= finding.confidence <= 1:
                raise ValueError("异常置信度必须在 0 到 1 之间")
            anomaly_ids.add(finding.evidence_id)

        if result.status is AnalysisStatus.NO_ANOMALY:
            if result.anomalies or result.hypotheses:
                raise ValueError("未定位到异常时不能返回异常或假设")
            return

        if not result.anomalies:
            raise ValueError("定位到异常时必须至少返回一条异常证据")
        if not result.hypotheses:
            raise ValueError("定位到异常时必须至少生成一条假设")

        for draft in result.hypotheses:
            if draft.source_anomaly_evidence_id not in anomaly_ids:
                raise ValueError(
                    f"假设必须锚定本次异常证据: {draft.source_anomaly_evidence_id}"
                )
            _require_text(draft.statement, "假设陈述")
            if not 0 <= draft.confidence <= 1:
                raise ValueError("假设置信度必须在 0 到 1 之间")
            _require_text(draft.mechanism, "假设机制")
            _require_text(draft.expected_evidence, "预期证据")
            _require_text(draft.falsification_condition, "否证条件")
            _require_text(draft.fastest_falsification_query, "最快否证查询")


def _parse_falsification_query(raw: str) -> FalsificationQuery | None:
    """解析最快否证查询；无法解析时返回 None，假设标记为不可验证。"""
    try:
        return FalsificationQuery.parse(raw)
    except ValueError as error:
        logger.warning("最快否证查询不可执行，假设标记为不可验证: %s", error)
        return None


def _select_anchor(
    evidence: tuple[Evidence, ...],
    anchor_evidence_id: str | None,
    symptom: Symptom | None = None,
) -> Evidence | None:
    """选择分析锚点：显式指定优先，其次匹配症状实体，最后退回第一条。"""
    if anchor_evidence_id is not None:
        for item in evidence:
            if item.evidence_id() == anchor_evidence_id:
                return item
        raise ValueError(f"锚点证据不存在: {anchor_evidence_id}")
    if not evidence:
        return None
    if symptom is not None:
        entity = symptom.managed_object_snapshot()
        for item in evidence:
            candidate = item.possibly_affected_entity()
            if (
                candidate.object_id() == entity.object_id()
                or candidate.name() == entity.name()
            ):
                return item
        logger.warning("未找到症状实体对应的证据，默认使用第一条证据")
    if len(evidence) > 1:
        logger.warning("未指定锚点指标，默认使用第一条证据")
    return next(iter(evidence), None)


def _unique_evidence(evidence: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
    """按 evidence_id 去重，保留首次出现的顺序。"""
    seen: set[str] = set()
    result: list[Evidence] = []
    for item in evidence:
        if item is None:
            raise ValueError("证据不能为空")
        if item.evidence_id() in seen:
            continue
        seen.add(item.evidence_id())
        result.append(item)
    return tuple(result)


def _require_text(value: str, field_name: str) -> None:
    """校验字符串字段非空。"""
    if not value or not value.strip():
        raise ValueError(f"{field_name}不能为空")
