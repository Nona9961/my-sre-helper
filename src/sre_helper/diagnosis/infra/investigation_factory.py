"""调查编排服务工厂。"""

from pathlib import Path

from sre_helper.config import load_investigation_config
from sre_helper.diagnosis.application.analysis import AnalysisService
from sre_helper.diagnosis.application.hypothesis_verification import (
    HypothesisVerificationService,
)
from sre_helper.diagnosis.application.investigation import (
    InvestigationOrchestrationService,
)
from sre_helper.diagnosis.infra.agentscope_agent import (
    AgentScopeDiagnosisAgent,
    create_deepseek_chat_model,
)
from sre_helper.diagnosis.infra.agentscope_hypothesis_verifier import (
    AgentScopeHypothesisVerifier,
)
from sre_helper.diagnosis.infra.rcaeval_tools import RCAEvalAgentToolkit


def create_investigation_orchestration_service(
    env_path: Path | None = None,
    case_path: str | Path | None = None,
    config_path: Path | None = None,
) -> InvestigationOrchestrationService:
    """创建默认调查编排服务：分析与会话验证共享同一个 DeepSeek 模型。"""
    config = load_investigation_config(config_path)
    model = create_deepseek_chat_model(env_path)
    analysis_toolkit = RCAEvalAgentToolkit(case_path) if case_path is not None else None
    verification_toolkit = (
        RCAEvalAgentToolkit(case_path) if case_path is not None else None
    )
    analysis_agent = AgentScopeDiagnosisAgent(
        model,
        toolkit=(analysis_toolkit.toolkit() if analysis_toolkit is not None else None),
        evidence_provider=(
            analysis_toolkit.evidence if analysis_toolkit is not None else None
        ),
    )
    verifier = AgentScopeHypothesisVerifier(
        model,
        toolkit=(
            verification_toolkit.toolkit() if verification_toolkit is not None else None
        ),
        evidence_provider=(
            verification_toolkit.evidence if verification_toolkit is not None else None
        ),
        tool_call_counter=(
            verification_toolkit.tool_call_count
            if verification_toolkit is not None
            else None
        ),
    )
    return InvestigationOrchestrationService(
        analysis_service=AnalysisService(analysis_agent),
        verification_service=HypothesisVerificationService(verifier),
        max_tool_calls=config.max_tool_calls,
        max_duration_seconds=config.max_duration_seconds,
        max_tokens=config.max_tokens,
    )
