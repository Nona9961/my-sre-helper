"""假设验证输出的 Pydantic 结构。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class HypothesisVerificationSchema(BaseModel):
    """AI 返回的单条假设验证结果。"""

    model_config = ConfigDict(extra="forbid")

    status: Literal["supported", "rejected", "inconclusive"]
    conclusion: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)
    reasoning_summary: str = Field(min_length=1)
