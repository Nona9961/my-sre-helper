"""全局结论合成的请求与结果契约。"""

from dataclasses import dataclass

from sre_helper.diagnosis.application.budget import InvestigationBudget
from sre_helper.diagnosis.domain.conclusion import RootCauseRanking
from sre_helper.diagnosis.domain.hypothesis import Hypothesis
from sre_helper.diagnosis.domain.symptom import Symptom


@dataclass(frozen=True)
class ConclusionSynthesisRequest:
    """一次全局结论合成请求。"""

    symptom: Symptom
    hypotheses: tuple[Hypothesis, ...]
    budget: InvestigationBudget | None = None


@dataclass(frozen=True)
class ConclusionSynthesisResult:
    """一次全局结论合成结果。"""

    ranking: RootCauseRanking
    summary: str
    recommended_actions: tuple[str, ...] = ()
