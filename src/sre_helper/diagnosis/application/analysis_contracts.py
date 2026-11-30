"""AI 分析的请求与结果契约。"""

from dataclasses import dataclass
from enum import StrEnum

from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.symptom import Symptom


class AnalysisStatus(StrEnum):
    """AI 分析结果状态。"""

    ANOMALY_FOUND = "anomaly_found"
    NO_ANOMALY = "no_anomaly"


@dataclass(frozen=True)
class AnalysisRequest:
    """一次 AI 分析请求。"""

    symptom: Symptom
    evidence: tuple[Evidence, ...]
    max_hypotheses: int = 4
    anchor_evidence: Evidence | None = None
    budget: InvestigationBudget | None = None


@dataclass(frozen=True)
class AnomalyFinding:
    """AI 判定为异常的 evidence。"""

    evidence_id: str
    reason: str
    confidence: float


@dataclass(frozen=True)
class HypothesisDraft:
    """AI 生成的待落地假设。"""

    statement: str
    source_anomaly_evidence_id: str
    confidence: float
    mechanism: str
    expected_evidence: str
    falsification_condition: str
    fastest_falsification_query: str


@dataclass(frozen=True)
class AnalysisResult:
    """AI 分析的结构化结果。"""

    status: AnalysisStatus
    anomalies: tuple[AnomalyFinding, ...]
    hypotheses: tuple[HypothesisDraft, ...]
    summary: str
    collected_evidence: tuple[Evidence, ...] = ()
    context_tokens: int = 0
    raw_data_bytes: int = 0
