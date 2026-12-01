"""评测用 RCAEval 调查服务装配。"""

from pathlib import Path

from sre_helper.diagnosis.application.investigation import (
    InvestigationOrchestrationService,
)
from sre_helper.diagnosis.infra.investigation_factory import (
    create_investigation_orchestration_service,
)
from sre_helper.evaluation.rcaeval.rcaeval_tools import RCAEvalAgentToolkit


def create_rcaeval_investigation_service(
    case_path: str | Path,
    env_path: Path | None = None,
    config_path: Path | None = None,
) -> InvestigationOrchestrationService:
    """为单个 RCAEval case 装配带独立工具会话的调查服务。"""
    return create_investigation_orchestration_service(
        env_path=env_path,
        config_path=config_path,
        analysis_session_factory=lambda: RCAEvalAgentToolkit(case_path),
        verification_session_factory=lambda: RCAEvalAgentToolkit(case_path),
    )
