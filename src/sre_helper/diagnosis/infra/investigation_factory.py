"""调查编排服务工厂。"""

from collections.abc import Callable
from pathlib import Path

from sre_helper.config import load_investigation_config
from sre_helper.diagnosis.application.analysis import AnalysisService
from sre_helper.diagnosis.application.conclusion_synthesis import (
    ConclusionSynthesisService,
)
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
from sre_helper.diagnosis.infra.conclusion_synthesis import (
    AgentScopeConclusionSynthesizer,
)
from sre_helper.diagnosis.infra.toolkit_session import ToolkitSession


def create_investigation_orchestration_service(
    env_path: Path | None = None,
    config_path: Path | None = None,
    *,
    analysis_session_factory: Callable[[], ToolkitSession] | None = None,
    verification_session_factory: Callable[[], ToolkitSession] | None = None,
) -> InvestigationOrchestrationService:
    """创建调查编排服务；工具会话由调用方注入，默认纯模型模式。"""
    config = load_investigation_config(config_path)
    model = create_deepseek_chat_model(env_path)
    analysis_agent = AgentScopeDiagnosisAgent(
        model,
        session_factory=analysis_session_factory,
    )
    verifier = AgentScopeHypothesisVerifier(
        model,
        session_factory=verification_session_factory,
    )
    synthesizer = AgentScopeConclusionSynthesizer(model)
    return InvestigationOrchestrationService(
        analysis_service=AnalysisService(analysis_agent),
        verification_service=HypothesisVerificationService(verifier),
        conclusion_synthesis_service=ConclusionSynthesisService(synthesizer),
        max_tool_calls=config.max_tool_calls,
        max_duration_seconds=config.max_duration_seconds,
        max_tokens=config.max_tokens,
    )
