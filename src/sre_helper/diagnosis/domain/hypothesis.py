from datetime import datetime
from enum import StrEnum

from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.time_description import ensure_utc


class HypothesisStatus(StrEnum):
    """假设状态。"""

    OPEN = "open"  # 待验证
    SUPPORTED = "supported"  # 有支持证据
    REJECTED = "rejected"  # 被证伪
    INCONCLUSIVE = "inconclusive"  # 证据不足


class Hypothesis:
    """假设实体：一条可证伪的因果断言及其调查过程。"""

    _statement: str  # 可证伪的因果断言
    _source_anomaly: Evidence  # 触发该假设的异常证据（定位闸门的产物）
    _mechanism: str  # 假设成立时的因果机制
    _expected_evidence: str  # 若假设成立，预期可观测到的证据
    _falsification_condition: str  # 能排除该假设的测量条件
    _status: HypothesisStatus  # 假设当前状态
    _evidence: list[Evidence]  # 该假设的调查证据台账
    _conclusion: str | None  # 假设收敛后的结论摘要；未收敛时为空
    _max_falsification_queries: int  # 本假设允许执行的最大否证查询数
    _used_falsification_queries: int  # 已执行的否证查询数
    _tool_calls: int  # 本假设累计的工具调用数，供外层汇总统计
    _status_changes: list[
        tuple[HypothesisStatus, str, datetime]
    ]  # 状态变更审计：(状态, 证据 ID, 时间)

    def __init__(
        self,
        statement: str,
        source_anomaly: Evidence,
        mechanism: str,
        expected_evidence: str,
        falsification_condition: str,
        max_falsification_queries: int,
    ) -> None:
        if not statement or not statement.strip():
            raise ValueError("假设陈述不能为空")
        if source_anomaly is None:
            raise ValueError("假设必须关联异常证据")
        if not mechanism or not mechanism.strip():
            raise ValueError("假设机制不能为空")
        if not expected_evidence or not expected_evidence.strip():
            raise ValueError("预期证据不能为空")
        if not falsification_condition or not falsification_condition.strip():
            raise ValueError("否证条件不能为空")
        if max_falsification_queries <= 0:
            raise ValueError("否证查询预算必须大于 0")

        self._statement = statement.strip()
        self._source_anomaly = source_anomaly
        self._mechanism = mechanism.strip()
        self._expected_evidence = expected_evidence.strip()
        self._falsification_condition = falsification_condition.strip()
        self._status = HypothesisStatus.OPEN
        self._evidence = []
        self._conclusion = None
        self._max_falsification_queries = max_falsification_queries
        self._used_falsification_queries = 0
        self._tool_calls = 0
        self._status_changes = []

    def statement(self) -> str:
        """假设陈述。"""
        return self._statement

    def source_anomaly(self) -> Evidence:
        """触发该假设的异常证据。"""
        return self._source_anomaly

    def mechanism(self) -> str:
        """假设成立时的因果机制。"""
        return self._mechanism

    def expected_evidence(self) -> str:
        """假设成立时预期可观测到的证据。"""
        return self._expected_evidence

    def falsification_condition(self) -> str:
        """排除该假设的测量条件。"""
        return self._falsification_condition

    def status(self) -> HypothesisStatus:
        """假设当前状态。"""
        return self._status

    def evidence(self) -> tuple[Evidence, ...]:
        """该假设的证据台账。"""
        return tuple(self._evidence)

    def conclusion(self) -> str | None:
        """假设收敛后的结论摘要。"""
        return self._conclusion

    def remaining_falsification_queries(self) -> int:
        """剩余否证查询预算。"""
        return self._max_falsification_queries - self._used_falsification_queries

    def add_evidence(self, evidence: Evidence) -> None:
        """把一次测量纳入该假设的证据台账。"""
        if evidence is None:
            raise ValueError("证据不能为空")
        self._evidence.append(evidence)

    def is_based_on(self, evidence: Evidence) -> bool:
        """该假设是否以给定异常证据为锚点。"""
        return self._source_anomaly == evidence

    def can_run_falsification_query(self) -> bool:
        """是否还可以执行否证查询。"""
        return self._used_falsification_queries < self._max_falsification_queries

    def record_tool_call(self) -> None:
        """记录一次工具调用。"""
        self._tool_calls += 1

    def record_falsification_query(self) -> None:
        """记录一次否证查询；超出本假设预算时拒绝。"""
        if not self.can_run_falsification_query():
            raise ValueError("否证查询预算已耗尽")
        self._used_falsification_queries += 1
        self._tool_calls += 1

    def tool_call_count(self) -> int:
        """本假设已使用的工具调用数，供外层汇总统计。"""
        return self._tool_calls

    def conclude(
        self,
        conclusion: str,
        status: HypothesisStatus,
        evidence_id: str,
        changed_at: datetime,
    ) -> None:
        """收敛假设：写入结论并记录状态变更。"""
        if self._status is not HypothesisStatus.OPEN:
            raise ValueError("假设已收敛，不能再次变更")
        if not conclusion or not conclusion.strip():
            raise ValueError("假设结论不能为空")
        if status is HypothesisStatus.OPEN:
            raise ValueError("收敛状态不能是 open")
        if not evidence_id or not evidence_id.strip():
            raise ValueError("状态变更的证据 ID 不能为空")
        if changed_at is None:
            raise ValueError("状态变更时间不能为空")
        ensure_utc(changed_at, "状态变更时间")

        self._conclusion = conclusion.strip()
        self._status = status
        self._status_changes.append((status, evidence_id.strip(), changed_at))
