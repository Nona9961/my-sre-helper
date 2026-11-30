"""诊断代理与假设验证端口协议。"""

from typing import Protocol

from sre_helper.diagnosis.application.analysis_contracts import (
    AnalysisRequest,
    AnalysisResult,
)
from sre_helper.diagnosis.application.verification_contracts import (
    HypothesisVerificationRequest,
    HypothesisVerificationResult,
)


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
