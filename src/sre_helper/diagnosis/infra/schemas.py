"""AI 分析输出的 Pydantic 结构。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AnomalyFindingSchema(BaseModel):
    """AI 返回的异常证据。"""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)


class HypothesisDraftSchema(BaseModel):
    """AI 返回的假设草案。"""

    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1)
    source_anomaly_evidence_id: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    mechanism: str = Field(min_length=1)
    expected_evidence: str = Field(min_length=1)
    falsification_condition: str = Field(min_length=1)
    fastest_falsification_query: str = Field(
        min_length=1,
        description=(
            '只读工具调用表达式，例如 get_metric(name="carts_cpu")；'
            "仅允许 get_metric/search_logs/trace_summary/call_graph "
            "及其真实参数名；start/end 只能是整数 epoch 秒，不确定时省略。"
        ),
    )


class AnalysisResultSchema(BaseModel):
    """AI 分析的结构化输出。"""

    model_config = ConfigDict(extra="forbid")

    status: Literal["anomaly_found", "no_anomaly"]
    anomalies: list[AnomalyFindingSchema] = Field(default_factory=list)
    hypotheses: list[HypothesisDraftSchema] = Field(default_factory=list)
    summary: str = Field(min_length=1)
