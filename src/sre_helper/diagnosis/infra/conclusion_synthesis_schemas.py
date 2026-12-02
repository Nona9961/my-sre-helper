"""全局结论合成输出的 Pydantic 结构。"""

from pydantic import BaseModel, ConfigDict, Field


class RankedHypothesisSchema(BaseModel):
    """合成结果中的单条根因排名。"""

    model_config = ConfigDict(extra="forbid")

    hypothesis_id: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    rationale: str = Field(min_length=1)


class ConclusionSynthesisSchema(BaseModel):
    """全局结论合成的结构化输出。"""

    model_config = ConfigDict(extra="forbid")

    primary_hypothesis_id: str | None = None
    ranked_hypotheses: list[RankedHypothesisSchema] = Field(default_factory=list)
    overall_confidence: float = Field(ge=0, le=1)
    summary: str = Field(min_length=1)
    recommended_actions: list[str] = Field(default_factory=list, max_length=3)
