"""诊断上下文聚合根。"""

from datetime import datetime

from sre_helper.diagnosis.domain.conclusion import CandidateRootCause, Conclusion
from sre_helper.diagnosis.domain.diag_status import DiagStatus
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.hypothesis import Hypothesis, HypothesisStatus
from sre_helper.diagnosis.domain.symptom import Symptom
from sre_helper.diagnosis.domain.time_description import TimeDescription, ensure_utc


class DiagContext:
    """
    聚合根，一次诊断的全过程
    """

    _id: int  # 诊断id
    _symptom: Symptom  # 症状声明
    _status: DiagStatus  # 诊断状态
    _hypotheses: list[Hypothesis]  # 假设集合
    _anomalies: list[Evidence]  # 已定位为异常的证据集合
    _evidences: list[Evidence]  # 本次调查已收集的测量证据
    _anomaly_reasons: dict[str, str]  # 异常判定理由：evidence_id -> AI 给出的理由
    _diagnosis_time: (
        TimeDescription  # 诊断时间描述：创建时只有起始时间，结案后包含结束时间
    )

    def __init__(
        self, context_id: int, symptom: Symptom, create_time: datetime
    ) -> None:
        """创建诊断上下文并初始化空集合与 created 状态。"""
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
        self._evidences = []
        self._anomaly_reasons = {}
        self._diagnosis_time = TimeDescription.only_start_time(create_time)

    def context_id(self) -> int:
        """诊断上下文 ID。"""
        return self._id

    def symptom(self) -> Symptom:
        """本次诊断的症状。"""
        return self._symptom

    def diagnosis_time(self) -> TimeDescription:
        """诊断时间描述：创建时只有起始时间，结案后包含结束时间。"""
        return self._diagnosis_time

    def status(self) -> DiagStatus:
        """诊断上下文当前状态。"""
        return self._status

    def hypotheses(self) -> tuple[Hypothesis, ...]:
        """本次诊断的假设集合。"""
        return tuple(self._hypotheses)

    def anomalies(self) -> tuple[Evidence, ...]:
        """已定位为异常的 evidence 集合。"""
        return tuple(self._anomalies)

    def evidences(self) -> tuple[Evidence, ...]:
        """本次调查已收集的测量证据集合。"""
        return tuple(self._evidences)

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

    def record_evidence(self, evidence: Evidence) -> None:
        """记录一条已收集的测量证据，按 evidence_id 去重。"""
        if evidence is None:
            raise ValueError("证据不能为空")
        if any(
            item.evidence_id() == evidence.evidence_id() for item in self._evidences
        ):
            return
        self._evidences.append(evidence)

    def record_anomaly(self, evidence: Evidence, reason: str = "") -> None:
        """记录一条被定位闸门判定为异常的证据及其判定理由。"""
        if evidence is None:
            raise ValueError("异常证据不能为空")
        if any(
            item.evidence_id() == evidence.evidence_id() for item in self._anomalies
        ):
            return
        self._anomalies.append(evidence)
        normalized_reason = reason.strip()
        if normalized_reason:
            self._anomaly_reasons[evidence.evidence_id()] = normalized_reason

    def find_evidence(self, evidence_id: str) -> Evidence | None:
        """按 evidence_id 在本次调查的测量与异常中回查证据。"""
        if not evidence_id or not evidence_id.strip():
            raise ValueError("证据 ID 不能为空")
        normalized = evidence_id.strip()
        for evidence in (*self._evidences, *self._anomalies):
            if evidence.evidence_id() == normalized:
                return evidence
        return None

    def anomaly_reason(self, evidence_id: str) -> str | None:
        """返回异常判定理由；非异常证据返回 None。"""
        return self._anomaly_reasons.get(evidence_id)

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
        if end_time <= self._diagnosis_time.start:
            raise ValueError("结束时间必须晚于创建时间")
        self._diagnosis_time = self._diagnosis_time.end_time(end_time)
        self._status = DiagStatus.CONCLUDED

    def build_conclusion(self) -> Conclusion:
        """由已结案上下文派生结论：仅 supported 假设进入有序候选根因。"""
        if self._status is not DiagStatus.CONCLUDED:
            raise ValueError("只有已结案的诊断上下文可以生成结论")

        supported = [
            (index, hypothesis)
            for index, hypothesis in enumerate(self._hypotheses)
            if hypothesis.status() is HypothesisStatus.SUPPORTED
        ]
        supported.sort(key=lambda item: (-item[1].confidence(), item[0]))
        root_causes = tuple(
            CandidateRootCause.create(
                statement=hypothesis.statement(),
                entity=hypothesis.source_anomaly().possibly_affected_entity(),
                confidence=hypothesis.confidence(),
                evidence_ids=hypothesis.supporting_evidence_ids(),
            )
            for _, hypothesis in supported
        )
        unresolved = tuple(
            hypothesis
            for hypothesis in self._hypotheses
            if hypothesis.status()
            in {HypothesisStatus.OPEN, HypothesisStatus.INCONCLUSIVE}
        )
        overall_confidence = max(
            (hypothesis.confidence() for _, hypothesis in supported), default=0.0
        )
        recommended_actions = tuple(
            f"核查 {hypothesis.source_anomaly().possibly_affected_entity().name()} 的 "
            f"{hypothesis.source_anomaly().signal()} 异常并确认根因"
            for _, hypothesis in supported
        )
        return Conclusion.create(
            anomalies=self._anomalies,
            hypotheses=self._hypotheses,
            root_causes=root_causes,
            recommended_actions=recommended_actions,
            confidence=overall_confidence,
            unresolved=unresolved,
        )
