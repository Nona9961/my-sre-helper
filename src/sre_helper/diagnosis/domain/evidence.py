from dataclasses import dataclass
from typing import Self

from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot
from sre_helper.diagnosis.domain.time_description import TimeDescription


@dataclass(frozen=True)
class Evidence:
    """一次工具调用返回的结构化测量，是结论可回溯的最小单位。"""

    _evidence_id: str  # 证据唯一标识；每次工具调用返回一条
    _possibly_affected_entity: (
        ManagedObjectSnapshot  # 可能受该证据影响的实体；保存诊断时的状态快照
    )
    _signal: str  # 观测信号（指标名、日志签名或变更项）
    _time_window: TimeDescription  # 测量覆盖的时间窗
    _value: str  # 测量值或观测结果
    _deviation: str  # 相对基线的偏离
    _signature: str  # 结构化指纹签名，用于压缩和匹配
    _raw_ref: str  # 原始数据引用，用于按 evidence_id 回查

    @classmethod
    def create(
        cls,
        evidence_id: str,
        possibly_affected_entity: ManagedObjectSnapshot,
        signal: str,
        time_window: TimeDescription,
        value: str,
        deviation: str,
        signature: str,
        raw_ref: str,
    ) -> Self:
        """创建证据：先校验和规范化，再分配实例。"""
        if not evidence_id or not evidence_id.strip():
            raise ValueError("证据 ID 不能为空")
        if possibly_affected_entity is None:
            raise ValueError("可能影响的实体不能为空")
        if not signal or not signal.strip():
            raise ValueError("证据信号不能为空")
        if time_window is None:
            raise ValueError("证据时间窗不能为空")
        if value is None:
            raise ValueError("证据值不能为空")
        if not deviation or not deviation.strip():
            raise ValueError("证据偏离不能为空")
        if not signature or not signature.strip():
            raise ValueError("证据签名不能为空")
        if not raw_ref or not raw_ref.strip():
            raise ValueError("证据原始引用不能为空")

        return cls(
            _evidence_id=evidence_id.strip(),
            _possibly_affected_entity=possibly_affected_entity,
            _signal=signal.strip(),
            _time_window=time_window,
            _value=str(value).strip(),
            _deviation=deviation.strip(),
            _signature=signature.strip(),
            _raw_ref=raw_ref.strip(),
        )
