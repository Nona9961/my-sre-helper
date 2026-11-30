"""症状值对象与报告渠道。"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot
from sre_helper.diagnosis.domain.time_description import TimeDescription


class ReportChannel(StrEnum):
    """症状报告渠道。"""

    NATURAL = "natural"  # 人工提问入口：人描述或贴日志/指标
    LOG = "log"  # 日志系统事件入口
    METRIC = "metric"  # 指标/告警系统事件入口


@dataclass(frozen=True)
class Symptom:
    """
    对于症状的描述。
    """

    _report_content: str  # 对于症状的声明或者报错信息，会发送给 AI，简短即可
    _report_time: TimeDescription  # 发生问题的时间或者时间窗口
    _report_channel: ReportChannel  # 报告渠道：natural / log / metric
    _managed_object_snapshot: (
        ManagedObjectSnapshot  # 受影响实体在诊断创建时刻的状态快照
    )
    _evidences: tuple[Evidence, ...]  # 本次症状报告携带的证据集合

    @classmethod
    def create(
        cls,
        report_content: str,
        time_description: TimeDescription,
        report_channel: ReportChannel,
        managed_object_snapshot: ManagedObjectSnapshot,
        evidences: Iterable[Evidence] = (),
    ) -> Self:
        """创建症状：先校验和规范化，再分配实例。"""
        if not report_content or not report_content.strip():
            raise ValueError("症状内容不能为空")
        if time_description is None:
            raise ValueError("报告时间不能为空")
        if report_channel is None:
            raise ValueError("报告渠道不能为空")
        if managed_object_snapshot is None:
            raise ValueError("受管对象快照不能为空")
        if evidences is None:
            raise ValueError("证据集合不能为空")

        normalized_evidences = tuple(evidences)
        if any(evidence is None for evidence in normalized_evidences):
            raise ValueError("证据不能为空")

        return cls(
            _report_content=report_content.strip(),
            _report_time=time_description,
            _report_channel=report_channel,
            _managed_object_snapshot=managed_object_snapshot,
            _evidences=normalized_evidences,
        )

    def report_content(self) -> str:
        """症状描述或报错信息。"""
        return self._report_content

    def report_time(self) -> TimeDescription:
        """症状发生的时间或时间窗口。"""
        return self._report_time

    def report_channel(self) -> ReportChannel:
        """症状报告渠道。"""
        return self._report_channel

    def managed_object_snapshot(self) -> ManagedObjectSnapshot:
        """受影响实体在诊断创建时刻的状态快照。"""
        return self._managed_object_snapshot

    def is_report_in_natural(self) -> bool:
        """是否由自然语言的方式报告。"""
        return self._report_channel == ReportChannel.NATURAL

    def evidences(self) -> tuple[Evidence, ...]:
        """本次症状报告携带的证据集合。"""
        return self._evidences
