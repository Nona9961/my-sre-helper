from datetime import UTC, datetime

from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.symptom import Symptom


def start_investigation(context_id: int, symptom: Symptom) -> DiagContext:
    """开始一次诊断：创建上下文并推进到分析状态。"""
    if context_id <= 0:
        raise ValueError("诊断上下文 ID 必须大于 0")
    if symptom is None:
        raise ValueError("症状不能为空")

    context = DiagContext(
        context_id=context_id,
        symptom=symptom,
        create_time=datetime.now(UTC),
    )
    context.begin_collecting()
    context.begin_analyzing()
    return context
