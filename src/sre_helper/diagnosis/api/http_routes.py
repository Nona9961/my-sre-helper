"""诊断入口的 HTTP 路由：自然语言与事件入口，接到异步调查编排。"""

import itertools
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from sre_helper.diagnosis.application.analysis_contracts import AnalysisResult
from sre_helper.diagnosis.application.investigation import (
    InvestigationOrchestrationService,
    InvestigationResult,
)
from sre_helper.diagnosis.application.ports import LowInformationProbe
from sre_helper.diagnosis.application.symptom_entry import (
    ClarificationRequest,
    ingest_event,
    open_natural_investigation,
)
from sre_helper.diagnosis.domain.conclusion import (
    CandidateRootCause,
    Conclusion,
    render_brief,
)
from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.hypothesis import Hypothesis
from sre_helper.diagnosis.domain.symptom import Symptom
from sre_helper.diagnosis.domain.time_description import TimeDescription
from sre_helper.shared.domain_types import ManagedObjectType

router = APIRouter(tags=["诊断入口"])
# 注意：context_id 为进程内计数，Core 不做持久化；重启或多 worker 会重置/各自计数。
# 如有需要请自行修改
_context_ids = itertools.count(1)


def get_investigation_service(request: Request) -> InvestigationOrchestrationService:
    """从应用组合根取得调查服务；未配置或构建失败返回 503。"""
    factory = getattr(request.app.state, "investigation_service_factory", None)
    if factory is None:
        raise HTTPException(status_code=503, detail="调查服务未配置")
    try:
        return factory()
    except Exception as error:
        raise HTTPException(
            status_code=503,
            detail=f"调查服务不可用: {type(error).__name__}",
        ) from error


def get_endpoint_probe(request: Request) -> LowInformationProbe:
    """从应用组合根取得低信息量探测端口。"""
    probe = getattr(request.app.state, "endpoint_probe", None)
    if probe is None:
        raise HTTPException(status_code=503, detail="事件探测服务未配置")
    return probe


InvestigationService = Annotated[
    InvestigationOrchestrationService,
    Depends(get_investigation_service),
]
ProbeService = Annotated[LowInformationProbe, Depends(get_endpoint_probe)]


class NaturalInvestigationRequest(BaseModel):
    """自然语言调查请求。"""

    model_config = ConfigDict(extra="forbid")

    report_content: str = Field(min_length=1, description="自然语言症状描述")
    affected_object_name: str | None = Field(default=None, description="受影响实体名")
    object_type: Literal["host", "service", "process"] | None = None
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None


class TimeWindowResponse(BaseModel):
    """证据时间窗。"""

    start: datetime
    end: datetime | None


class SymptomResponse(BaseModel):
    """归一化后的症状视图。"""

    content: str
    channel: str
    start: datetime
    end: datetime | None
    entity_id: str
    entity_type: str
    entity_name: str


class EvidenceResponse(BaseModel):
    """结构化测量视图。"""

    evidence_id: str
    entity_id: str
    entity_name: str
    signal_kind: str
    signal: str
    value: str
    deviation: str
    time_window: TimeWindowResponse
    raw_ref: str


class RootCauseResponse(BaseModel):
    """候选根因视图。"""

    hypothesis_id: str
    statement: str
    entity_id: str
    entity_name: str
    confidence: float
    evidence_ids: list[str]


class HypothesisResponse(BaseModel):
    """假设视图。"""

    hypothesis_id: str
    statement: str
    status: str
    confidence: float
    evidence_ids: list[str]
    conclusion: str | None


class ConclusionResponse(BaseModel):
    """结构化结论视图。"""

    anomalies: list[EvidenceResponse]
    hypotheses: list[HypothesisResponse]
    primary_root_cause: RootCauseResponse | None = None
    root_causes: list[RootCauseResponse]
    recommended_actions: list[str]
    confidence: float
    unresolved: list[HypothesisResponse]
    anomaly_reasons: dict[str, str] = Field(default_factory=dict)


class InvestigationResponse(BaseModel):
    """完整调查响应。"""

    context_id: int
    status: str
    budget_exhausted: bool
    context_tokens: int
    raw_data_bytes: int
    token_byte_ratio: float | None
    low_information: bool = False
    probe_attempted: bool = False
    symptom: SymptomResponse
    conclusion: ConclusionResponse
    brief: str
    shared_evidence: dict[str, list[str]] = Field(default_factory=dict)
    synthesis_fallback: bool = False


class ClarificationResponse(BaseModel):
    """缺锚点时的反问响应。"""

    status: Literal["clarification_required"] = "clarification_required"
    missing_fields: list[str]
    question: str
    original_input: str


@router.post(
    "/investigations",
    response_model=InvestigationResponse | ClarificationResponse,
)
async def create_natural_investigation(
    request: NaturalInvestigationRequest,
    service: InvestigationService,
) -> InvestigationResponse | ClarificationResponse:
    """自然语言入口：锚点齐全时创建上下文并执行调查，否则返回反问。"""
    try:
        opened = open_natural_investigation(
            context_id=next(_context_ids),
            report_content=request.report_content,
            affected_object_name=request.affected_object_name,
            object_type=(
                ManagedObjectType(request.object_type)
                if request.object_type is not None
                else None
            ),
            report_time=_to_time_description(request.start, request.end),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    if isinstance(opened, ClarificationRequest):
        return ClarificationResponse(
            missing_fields=list(opened.missing_fields),
            question=opened.question,
            original_input=opened.original_input,
        )
    result = await _investigate(service, opened)
    return _to_investigation_response(result)


# 注意：Core 不校验 endpoint 目标，不做 SSRF 防护；若该入口暴露给非可信调用方，
# 部署方需在网关/网络层限制可探测地址范围或自行加固。
@router.post("/events", response_model=InvestigationResponse)
async def ingest_event_route(
    payload: dict[str, Any],
    service: InvestigationService,
    probe: ProbeService,
) -> InvestigationResponse:
    """事件入口：自动开调查；缺锚点时记低信息量症状并做一次探测。"""
    try:
        event = await ingest_event(
            context_id=next(_context_ids),
            payload=payload,
            probe=probe,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    result = await _investigate(service, event.context)
    return _to_investigation_response(
        result,
        low_information=event.low_information,
        probe_attempted=event.probe_attempted,
    )


async def _investigate(
    service: InvestigationOrchestrationService,
    context: DiagContext,
) -> InvestigationResult:
    """异步执行调查编排，并把执行失败映射为 HTTP 错误。"""
    try:
        return await service.investigate(
            context_id=context.context_id(),
            symptom=context.symptom(),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail=f"调查执行失败: {type(error).__name__}",
        ) from error


def _to_time_description(
    start: datetime | None, end: datetime | None
) -> TimeDescription | None:
    """把请求时间转换为领域时间描述；缺起始时间表示未提供。"""
    if start is None:
        return None
    return TimeDescription(start=start, end=end)


def _to_investigation_response(
    result: InvestigationResult,
    *,
    low_information: bool = False,
    probe_attempted: bool = False,
) -> InvestigationResponse:
    """把调查结果转换为 HTTP 响应。"""
    context = result.context
    ratio = (
        result.context_tokens / result.raw_data_bytes
        if result.raw_data_bytes > 0
        else None
    )
    return InvestigationResponse(
        context_id=context.context_id(),
        status=context.status().value,
        budget_exhausted=result.budget_exhausted,
        context_tokens=result.context_tokens,
        raw_data_bytes=result.raw_data_bytes,
        token_byte_ratio=ratio,
        low_information=low_information,
        probe_attempted=probe_attempted,
        symptom=_to_symptom_response(context.symptom()),
        conclusion=_to_conclusion_response(result.conclusion, result.analysis_result),
        brief=render_brief(result.conclusion),
        shared_evidence={
            evidence_id: list(statements)
            for evidence_id, statements in result.shared_evidence
        },
        synthesis_fallback=result.synthesis_fallback,
    )


def _to_symptom_response(symptom: Symptom) -> SymptomResponse:
    """把症状值对象转换为响应视图。"""
    entity = symptom.managed_object_snapshot()
    return SymptomResponse(
        content=symptom.report_content(),
        channel=symptom.report_channel().value,
        start=symptom.report_time().start,
        end=symptom.report_time().end,
        entity_id=entity.object_id(),
        entity_type=entity.object_type().value,
        entity_name=entity.name(),
    )


def _to_conclusion_response(
    conclusion: Conclusion, analysis_result: AnalysisResult
) -> ConclusionResponse:
    """把结论值对象转换为响应视图。"""
    anomaly_reasons: dict[str, str] = {
        item.evidence_id: item.reason for item in analysis_result.anomalies
    }
    primary = conclusion.primary_root_cause()
    return ConclusionResponse(
        anomalies=[_to_evidence_response(item) for item in conclusion.anomalies()],
        hypotheses=[_to_hypothesis_response(item) for item in conclusion.hypotheses()],
        primary_root_cause=(
            _to_root_cause_response(primary) if primary is not None else None
        ),
        root_causes=[
            _to_root_cause_response(item) for item in conclusion.root_causes()
        ],
        recommended_actions=list(conclusion.recommended_actions()),
        confidence=conclusion.confidence(),
        unresolved=[_to_hypothesis_response(item) for item in conclusion.unresolved()],
        anomaly_reasons=anomaly_reasons,
    )


def _to_root_cause_response(item: CandidateRootCause) -> RootCauseResponse:
    """把候选根因值对象转换为响应视图。"""
    return RootCauseResponse(
        hypothesis_id=item.hypothesis_id(),
        statement=item.statement(),
        entity_id=item.entity().object_id(),
        entity_name=item.entity().name(),
        confidence=item.confidence(),
        evidence_ids=list(item.evidence_ids()),
    )


def _to_evidence_response(evidence: Evidence) -> EvidenceResponse:
    """把证据值对象转换为响应视图。"""
    entity = evidence.possibly_affected_entity()
    return EvidenceResponse(
        evidence_id=evidence.evidence_id(),
        entity_id=entity.object_id(),
        entity_name=entity.name(),
        signal_kind=evidence.signal_kind().value,
        signal=evidence.signal(),
        value=evidence.value(),
        deviation=evidence.deviation(),
        time_window=TimeWindowResponse(
            start=evidence.time_window().start,
            end=evidence.time_window().end,
        ),
        raw_ref=evidence.raw_ref(),
    )


def _to_hypothesis_response(hypothesis: Hypothesis) -> HypothesisResponse:
    """把假设对象转换为响应视图。"""
    return HypothesisResponse(
        hypothesis_id=hypothesis.hypothesis_id(),
        statement=hypothesis.statement(),
        status=hypothesis.status().value,
        confidence=hypothesis.confidence(),
        evidence_ids=list(hypothesis.supporting_evidence_ids()),
        conclusion=hypothesis.conclusion(),
    )
