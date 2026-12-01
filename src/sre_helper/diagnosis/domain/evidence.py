"""证据值对象与信号类型。"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot
from sre_helper.diagnosis.domain.time_description import TimeDescription


class SignalKind(StrEnum):
    """证据所属的遥测信号类型。"""

    METRIC = "metric"
    LOG = "log"
    TRACE = "trace"
    META = "meta"


@dataclass(frozen=True)
class Evidence:
    """一次工具调用返回的结构化测量，是结论可回溯的最小单位。"""

    _evidence_id: str  # 证据唯一标识；每次工具调用返回一条
    _possibly_affected_entity: (
        ManagedObjectSnapshot  # 可能受该证据影响的实体；保存诊断时的状态快照
    )
    _signal_kind: SignalKind  # 信号类型：metric / log / trace
    _signal: str  # 观测信号（指标名、日志签名或 trace 操作名）
    _time_window: TimeDescription  # 测量覆盖的时间窗
    _value: str  # 测量值或观测结果
    _deviation: str  # 相对基线的偏离
    _signature: str  # 结构化指纹签名，用于压缩和匹配
    _raw_ref: str  # 原始数据引用，用于按 evidence_id 回查
    _trace_id: str | None = None  # 关联 trace ID
    _span_id: str | None = None  # 关联 span ID
    _request_id: str | None = None  # 关联请求 ID
    _labels: tuple[tuple[str, str], ...] = ()  # 资源标签，用于跨信号收窄查询

    @classmethod
    def create(
        cls,
        evidence_id: str,
        possibly_affected_entity: ManagedObjectSnapshot,
        signal_kind: SignalKind,
        signal: str,
        time_window: TimeDescription,
        value: str,
        deviation: str,
        signature: str,
        raw_ref: str,
        trace_id: str | None = None,
        span_id: str | None = None,
        request_id: str | None = None,
        labels: Iterable[tuple[str, str]] = (),
    ) -> Self:
        """创建证据：先校验和规范化，再分配实例。"""
        if not evidence_id or not evidence_id.strip():
            raise ValueError("证据 ID 不能为空")
        if possibly_affected_entity is None:
            raise ValueError("可能影响的实体不能为空")
        if not isinstance(signal_kind, SignalKind):
            raise ValueError("证据信号类型非法")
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

        normalized_trace_id = _normalize_optional(trace_id)
        normalized_span_id = _normalize_optional(span_id)
        if normalized_span_id is not None and normalized_trace_id is None:
            raise ValueError("带 span_id 的证据必须包含 trace_id")
        normalized_labels = tuple(
            (str(key).strip(), str(label_value).strip()) for key, label_value in labels
        )
        if any(not key or not label_value for key, label_value in normalized_labels):
            raise ValueError("证据标签的键和值不能为空")

        return cls(
            _evidence_id=evidence_id.strip(),
            _possibly_affected_entity=possibly_affected_entity,
            _signal_kind=signal_kind,
            _signal=signal.strip(),
            _time_window=time_window,
            _value=str(value).strip(),
            _deviation=deviation.strip(),
            _signature=signature.strip(),
            _raw_ref=raw_ref.strip(),
            _trace_id=normalized_trace_id,
            _span_id=normalized_span_id,
            _request_id=_normalize_optional(request_id),
            _labels=normalized_labels,
        )

    def evidence_id(self) -> str:
        """证据唯一标识。"""
        return self._evidence_id

    def possibly_affected_entity(self) -> ManagedObjectSnapshot:
        """可能受该证据影响的实体快照。"""
        return self._possibly_affected_entity

    def signal_kind(self) -> SignalKind:
        """证据所属的信号类型。"""
        return self._signal_kind

    def signal(self) -> str:
        """观测信号。"""
        return self._signal

    def time_window(self) -> TimeDescription:
        """测量覆盖的时间窗。"""
        return self._time_window

    def value(self) -> str:
        """测量值或观测结果。"""
        return self._value

    def deviation(self) -> str:
        """相对基线的偏离描述。"""
        return self._deviation

    def signature(self) -> str:
        """结构化指纹签名。"""
        return self._signature

    def raw_ref(self) -> str:
        """原始数据引用。"""
        return self._raw_ref

    def trace_id(self) -> str | None:
        """关联的 trace ID。"""
        return self._trace_id

    def span_id(self) -> str | None:
        """关联的 span ID。"""
        return self._span_id

    def request_id(self) -> str | None:
        """关联的请求 ID。"""
        return self._request_id

    def labels(self) -> tuple[tuple[str, str], ...]:
        """资源标签。"""
        return self._labels


def _normalize_optional(value: str | None) -> str | None:
    """去掉可选字符串首尾空白；空字符串视为未提供。"""
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None
