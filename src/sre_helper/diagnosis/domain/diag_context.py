"""诊断上下文聚合根。"""

from datetime import datetime

from sre_helper.diagnosis.domain.conclusion import (
    CandidateRootCause,
    Conclusion,
    RootCauseRank,
    RootCauseRanking,
)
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

    def hypothesis(self, hypothesis_id: str) -> Hypothesis:
        """按 ID 查找当前上下文中的假设；不存在时抛错。"""
        if not hypothesis_id or not hypothesis_id.strip():
            raise ValueError("假设 ID 不能为空")
        normalized_id = hypothesis_id.strip()
        for hypothesis in self._hypotheses:
            if hypothesis.hypothesis_id() == normalized_id:
                return hypothesis
        raise ValueError(f"假设不存在: {hypothesis_id}")

    def next_hypothesis_id(self) -> str:
        """生成当前诊断上下文内唯一的假设 ID。"""
        return f"h-{self._id}-{len(self._hypotheses) + 1}"

    def conclude_hypothesis(
        self,
        hypothesis_id: str,
        conclusion: str,
        status: HypothesisStatus,
        evidence_id: str,
        changed_at: datetime,
    ) -> None:
        """按 ID 收敛假设；状态变更只能通过此聚合根入口。"""
        hypothesis = self.hypothesis(hypothesis_id)
        hypothesis._conclude(conclusion, status, evidence_id, changed_at)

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

    def record_anomaly(self, evidence: Evidence) -> None:
        """记录一条被定位闸门判定为异常的证据，按 evidence_id 去重。"""
        if evidence is None:
            raise ValueError("异常证据不能为空")
        if any(
            item.evidence_id() == evidence.evidence_id() for item in self._anomalies
        ):
            return
        self._anomalies.append(evidence)

    def add_hypothesis(self, hypothesis: Hypothesis) -> None:
        """加入一条假设；假设必须基于已定位的异常证据且 ID 不重复。"""
        if hypothesis is None:
            raise ValueError("假设不能为空")
        if not any(hypothesis.is_based_on(evidence) for evidence in self._anomalies):
            raise ValueError("假设必须关联已定位的异常")
        if any(
            item.hypothesis_id() == hypothesis.hypothesis_id()
            for item in self._hypotheses
        ):
            raise ValueError(f"假设 ID 已存在: {hypothesis.hypothesis_id()}")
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

    def build_conclusion(
        self,
        ranking: RootCauseRanking | None = None,
        recommended_actions: tuple[str, ...] | None = None,
    ) -> Conclusion:
        """由已结案上下文、全局合成排序与 AI 建议动作派生结论。"""
        if self._status is not DiagStatus.CONCLUDED:
            raise ValueError("只有已结案的诊断上下文可以生成结论")

        if ranking is None:
            ranking = self._fallback_root_cause_ranking()

        hypotheses_by_id = {
            hypothesis.hypothesis_id(): hypothesis for hypothesis in self._hypotheses
        }
        root_causes: list[CandidateRootCause] = []
        for rank in ranking.ranks():
            hypothesis = hypotheses_by_id.get(rank.hypothesis_id())
            if hypothesis is None:
                raise ValueError(f"根因排名引用了不存在的假设: {rank.hypothesis_id()}")
            if hypothesis.status() is not HypothesisStatus.SUPPORTED:
                raise ValueError(
                    f"根因排名只能引用 supported 假设: {rank.hypothesis_id()}"
                )
            root_causes.append(
                CandidateRootCause.create(
                    hypothesis_id=hypothesis.hypothesis_id(),
                    statement=hypothesis.statement(),
                    entity=hypothesis.source_anomaly().possibly_affected_entity(),
                    confidence=rank.confidence(),
                    evidence_ids=hypothesis.supporting_evidence_ids(),
                )
            )

        primary = None
        if ranking.primary_hypothesis_id() is not None:
            primary = next(
                (
                    item
                    for item in root_causes
                    if item.hypothesis_id() == ranking.primary_hypothesis_id()
                ),
                None,
            )
            if primary is None:
                raise ValueError("主根因不在候选根因中")

        unresolved = tuple(
            hypothesis
            for hypothesis in self._hypotheses
            if hypothesis.status()
            in {HypothesisStatus.OPEN, HypothesisStatus.INCONCLUSIVE}
        )
        action_texts = tuple(
            action.strip()
            for action in (recommended_actions or ())
            if action and action.strip()
        )
        if not action_texts:
            action_texts = tuple(
                f"核查 {root_cause.entity().name()} 的异常并确认根因"
                for root_cause in root_causes
            )
        if not root_causes:
            action_texts = ()
        return Conclusion.create(
            anomalies=self._anomalies,
            hypotheses=self._hypotheses,
            root_causes=root_causes,
            primary_root_cause=primary,
            recommended_actions=action_texts,
            confidence=ranking.overall_confidence(),
            unresolved=unresolved,
        )

    def _fallback_root_cause_ranking(self) -> RootCauseRanking:
        """无全局合成结果时，按初始置信度做确定性排序。"""
        supported = [
            (index, hypothesis)
            for index, hypothesis in enumerate(self._hypotheses)
            if hypothesis.status() is HypothesisStatus.SUPPORTED
        ]
        supported.sort(key=lambda item: (-item[1].confidence(), item[0]))
        ranks = tuple(
            RootCauseRank.create(
                hypothesis_id=hypothesis.hypothesis_id(),
                confidence=hypothesis.confidence(),
                rationale="确定性回退：按假设初始置信度排序",
            )
            for _, hypothesis in supported
        )
        primary = ranks[0].hypothesis_id() if ranks else None
        overall = ranks[0].confidence() if ranks else 0.0
        return RootCauseRanking.create(
            primary_hypothesis_id=primary,
            ranks=ranks,
            overall_confidence=overall,
        )
