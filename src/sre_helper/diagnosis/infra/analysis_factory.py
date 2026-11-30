"""分析服务工厂。"""

from pathlib import Path

from sre_helper.diagnosis.application.analysis import AnalysisService
from sre_helper.diagnosis.infra.agentscope_agent import (
    AgentScopeDiagnosisAgent,
    create_deepseek_chat_model,
)
from sre_helper.diagnosis.infra.rcaeval_tools import RCAEvalAgentToolkit


def create_analysis_service(
    env_path: Path | None = None,
    case_path: str | Path | None = None,
) -> AnalysisService:
    """创建默认的 AI 分析服务；提供 case_path 时启用 RCAEval 工具。"""
    model = create_deepseek_chat_model(env_path)
    if case_path is None:
        return AnalysisService(AgentScopeDiagnosisAgent(model))
    agent_toolkit = RCAEvalAgentToolkit(case_path)
    return AnalysisService(
        AgentScopeDiagnosisAgent(
            model,
            toolkit=agent_toolkit.toolkit(),
            evidence_provider=agent_toolkit.evidence,
        )
    )
