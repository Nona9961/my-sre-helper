"""指标快照到症状与证据的适配器。"""

import hashlib
import statistics
from datetime import datetime

from sre_helper.diagnosis.api.metric_data import MetricSnapshot
from sre_helper.diagnosis.domain.evidence import Evidence, SignalKind
from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot
from sre_helper.diagnosis.domain.symptom import ReportChannel, Symptom
from sre_helper.diagnosis.domain.time_description import TimeDescription
from sre_helper.managed_object.domain.managed_object import ManagedObjectType

_DEFAULT_REPORT_CONTENT = "监测到指标异常"


def adapt_metric_snapshot(
    snapshot: MetricSnapshot,
    report_time: TimeDescription,
    affected_object: ManagedObjectSnapshot,
    report_content: str | None = None,
    object_type: ManagedObjectType = ManagedObjectType.SERVICE,
) -> Symptom:
    """把指标快照适配为携带证据的症状。"""
    if snapshot is None:
        raise ValueError("指标快照不能为空")
    if report_time is None:
        raise ValueError("报告时间不能为空")
    if affected_object is None:
        raise ValueError("受影响实体不能为空")
    if object_type is None:
        raise ValueError("受管对象类型不能为空")

    # 报告时间窗之前作为基线，窗口内作为观测；无结束时间时取到快照最后一点
    window_start = report_time.start
    window_end = report_time.end or snapshot.timestamps()[-1]
    if window_end < window_start:
        raise ValueError("报告时间窗结束时间不能早于开始时间")
    if (
        window_end < snapshot.timestamps()[0]
        or window_start > snapshot.timestamps()[-1]
    ):
        raise ValueError("报告时间窗与指标数据没有交集")

    # 每条指标序列独立生成一条 Evidence；窗口内完全没有有效值的序列跳过
    evidences: list[Evidence] = []
    for metric_name, values in snapshot.columns():
        observed, baseline = _split_values(
            snapshot.timestamps(), values, window_start, window_end
        )
        if not observed:
            continue
        evidences.append(
            _to_evidence(
                snapshot,
                metric_name,
                observed,
                baseline,
                window_start,
                window_end,
                object_type,
            )
        )

    return Symptom.create(
        report_content=_normalize_report_content(report_content),
        time_description=report_time,
        report_channel=ReportChannel.METRIC,
        managed_object_snapshot=affected_object,
        evidences=tuple(evidences),
    )


def _normalize_report_content(report_content: str | None) -> str:
    """调用方未提供症状描述时使用默认文案。"""
    if report_content and report_content.strip():
        return report_content.strip()
    return _DEFAULT_REPORT_CONTENT


def _split_values(
    timestamps: tuple[datetime, ...],
    values: tuple[float | None, ...],
    window_start: datetime,
    window_end: datetime,
) -> tuple[list[float], list[float]]:
    """按报告时间窗拆成观测值和基线值，忽略缺测点。"""
    observed = [
        value
        for timestamp, value in zip(timestamps, values, strict=True)
        if window_start <= timestamp <= window_end and value is not None
    ]
    baseline = [
        value
        for timestamp, value in zip(timestamps, values, strict=True)
        if timestamp < window_start and value is not None
    ]
    return observed, baseline


def _to_evidence(
    snapshot: MetricSnapshot,
    metric_name: str,
    observed: list[float],
    baseline: list[float],
    window_start: datetime,
    window_end: datetime,
    object_type: ManagedObjectType,
) -> Evidence:
    """把一条指标序列在窗口内的统计量封装为 Evidence。"""
    observed_mean = statistics.fmean(observed)
    time_window = (
        TimeDescription.only_start_time(window_start)
        if window_end == window_start
        else TimeDescription(start=window_start, end=window_end)
    )

    entity_name = _entity_name(metric_name)
    return Evidence.create(
        evidence_id=_evidence_id(
            snapshot.source_ref(), metric_name, window_start, window_end
        ),
        possibly_affected_entity=ManagedObjectSnapshot.create(
            object_id=entity_name,
            object_type=object_type,
            name=entity_name,
        ),
        signal_kind=SignalKind.METRIC,
        signal=metric_name,
        time_window=time_window,
        value=(
            f"均值 {_format_number(observed_mean)}，"
            f"最小 {_format_number(min(observed))}，"
            f"最大 {_format_number(max(observed))}，"
            f"样本 {len(observed)}"
        ),
        deviation=_format_deviation(baseline, observed_mean),
        signature=(
            f"{entity_name}|{_signal_name(metric_name)}|"
            f"均值 {_format_number(observed_mean)}"
        ),
        raw_ref=f"{snapshot.source_ref()}#{metric_name}",
    )


def _format_deviation(baseline: list[float], observed_mean: float) -> str:
    """生成相对基线的偏离描述；无基线时明确标注。"""
    if not baseline:
        return "无基线数据"

    baseline_mean = statistics.fmean(baseline)
    if baseline_mean == 0:
        return f"基线均值 0，窗口均值 {_format_number(observed_mean)}"

    change = (observed_mean - baseline_mean) / abs(baseline_mean) * 100
    return (
        f"基线均值 {_format_number(baseline_mean)}，"
        f"窗口均值 {_format_number(observed_mean)}，"
        f"相对变化 {change:+.2f}%"
    )


def _format_number(value: float) -> str:
    """紧凑格式化数值，避免长浮点尾巴。"""
    if value == 0:
        return "0"
    return f"{value:.6g}"


def _evidence_id(
    source_ref: str,
    metric_name: str,
    window_start: datetime,
    window_end: datetime,
) -> str:
    """按来源、指标名和时间窗生成稳定 evidence_id。"""
    fingerprint = (
        f"{source_ref}|{metric_name}|"
        f"{window_start.isoformat()}|{window_end.isoformat()}"
    )
    return "ev-" + hashlib.sha1(fingerprint.encode("utf-8")).hexdigest()[:16]


def _entity_name(metric_name: str) -> str:
    """从指标名解析实体名：第一条下划线之前的部分。"""
    if "_" not in metric_name:
        raise ValueError(f"指标名缺少实体前缀: {metric_name}")
    return metric_name.split("_", 1)[0]


def _signal_name(metric_name: str) -> str:
    """从指标名解析信号名：第一条下划线之后的部分。"""
    if "_" not in metric_name:
        raise ValueError(f"指标名缺少实体前缀: {metric_name}")
    return metric_name.split("_", 1)[1]
