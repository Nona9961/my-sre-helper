"""假设验证请求与结果契约。"""

from dataclasses import dataclass

from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.hypothesis import Hypothesis, HypothesisStatus


@dataclass(frozen=True)
class HypothesisVerificationRequest:
    """一条假设的验证请求。"""

    hypothesis: Hypothesis
    evidence: tuple[Evidence, ...]
    remaining_falsification_queries: int
    budget: InvestigationBudget | None = None


@dataclass(frozen=True)
class HypothesisVerificationResult:
    """一条假设的验证结果。"""

    status: HypothesisStatus
    conclusion: str
    evidence_ids: tuple[str, ...]
    reasoning_summary: str
    collected_evidence: tuple[Evidence, ...] = ()
    tool_call_count: int = 0
