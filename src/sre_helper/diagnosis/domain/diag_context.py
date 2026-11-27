from datetime import datetime

from sre_helper.diagnosis.domain.diag_status import DiagStatus
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.hypothesis import Hypothesis
from sre_helper.diagnosis.domain.symptom import Symptom
from sre_helper.diagnosis.domain.time_description import ensure_utc


class DiagContext:
    """
    聚合根，一次诊断的全过程
    """

    _id: int  # 诊断id
    _symptom: Symptom  # 症状声明
    _status: DiagStatus  # 诊断状态
    _hypotheses: list[Hypothesis]  # 假设集合
    _anomalies: list[Evidence]  # 已定位为异常的证据集合
    _diag_time: datetime  # 创建时间
    _end_time: datetime | None  # 结案时间

    def __init__(
        self, context_id: int, symptom: Symptom, create_time: datetime
    ) -> None:
        if symptom is None:
            raise ValueError("症状不能为空")
        if create_time is None:
            raise ValueError("创建时间不能为空")
        ensure_utc(create_time, "创建时间")

        self._id = context_id
        self._symptom = symptom
        self._status = DiagStatus.CREATED
        self._hypotheses = []
        self._anomalies = []
        self._diag_time = create_time
        self._end_time = None

    def begin_collecting(self) -> None:
        """由 created 进入 collecting。"""
        if self._status is not DiagStatus.CREATED:
            raise ValueError("只有 created 状态可以开始采集")
        self._status = DiagStatus.COLLECTING

    def begin_analyzing(self) -> None:
        """由 collecting 进入 analyzing。"""
        if self._status is not DiagStatus.COLLECTING:
            raise ValueError("只有 collecting 状态可以进入分析")
        self._status = DiagStatus.ANALYZING

    def record_anomaly(self, evidence: Evidence) -> None:
        """记录一条被定位闸门判定为异常的证据。"""
        if evidence is None:
            raise ValueError("异常证据不能为空")
        self._anomalies.append(evidence)

    def add_hypothesis(self, hypothesis: Hypothesis) -> None:
        """加入一条假设；假设必须基于已定位的异常证据。"""
        if hypothesis is None:
            raise ValueError("假设不能为空")
        if not any(hypothesis.is_based_on(evidence) for evidence in self._anomalies):
            raise ValueError("假设必须关联已定位的异常")
        self._hypotheses.append(hypothesis)

    def conclude(self, end_time: datetime) -> None:
        """结案并记录结束时间。"""
        if self._status is DiagStatus.CONCLUDED:
            raise ValueError("诊断上下文已结案")
        if end_time is None:
            raise ValueError("结束时间不能为空")
        ensure_utc(end_time, "结束时间")
        if end_time < self._diag_time:
            raise ValueError("结束时间不能早于创建时间")
        self._status = DiagStatus.CONCLUDED
        self._end_time = end_time
