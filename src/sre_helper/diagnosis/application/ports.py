"""诊断代理、假设验证与低信息量探测端口协议。"""

from typing import Protocol

from sre_helper.diagnosis.application.analysis_contracts import (
    AnalysisRequest,
    AnalysisResult,
)
from sre_helper.diagnosis.application.conclusion_contracts import (
    ConclusionSynthesisRequest,
    ConclusionSynthesisResult,
)
from sre_helper.diagnosis.application.verification_contracts import (
    HypothesisVerificationRequest,
    HypothesisVerificationResult,
)
from sre_helper.diagnosis.domain.evidence import Evidence


class DiagnosisAgent(Protocol):
    """AI 诊断分析端口。"""

    async def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        """分析症状与证据，返回异常判断和假设草案。"""
        ...


class HypothesisVerifier(Protocol):
    """AI 假设验证端口。"""

    async def verify(
        self, request: HypothesisVerificationRequest
    ) -> HypothesisVerificationResult:
        """在独立会话中验证一条假设。"""
        ...


class ConclusionSynthesizer(Protocol):
    """全局结论合成端口。"""

    async def synthesize(
        self, request: ConclusionSynthesisRequest
    ) -> ConclusionSynthesisResult:
        """综合全部假设的验证结果，返回主根因与候选排序。"""
        ...


class LowInformationProbe(Protocol):
    """低信息量事件的一次探测；实现由采集接入域提供。"""

    async def probe(self, target: str | None) -> Evidence | None:
        """探测目标是否存活；无可用目标时返回 None。"""
        ...
