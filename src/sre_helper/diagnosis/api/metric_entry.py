from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sre_helper.diagnosis.api.metric_adapter import adapt_metric_snapshot
from sre_helper.diagnosis.api.metric_data import (
    MetricSnapshot,
    read_metric_file,
    read_metric_json,
    read_metric_text,
)
from sre_helper.diagnosis.application.investigation import start_investigation
from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot
from sre_helper.diagnosis.domain.symptom import Symptom
from sre_helper.diagnosis.domain.time_description import TimeDescription
from sre_helper.managed_object.domain.managed_object import ManagedObjectType


def start_from_offline_file(
    path: str | Path,
    affected_object_name: str,
    context_id: int,
    report_content: str | None = None,
    object_type: ManagedObjectType = ManagedObjectType.SERVICE,
    report_time: TimeDescription | None = None,
) -> DiagContext:
    """离线入口：读取指标文件后生成诊断上下文。"""
    return start_investigation(
        context_id=context_id,
        symptom=ingest_offline_file(
            path=path,
            affected_object_name=affected_object_name,
            report_content=report_content,
            object_type=object_type,
            report_time=report_time,
        ),
    )


def start_from_pushed_metrics(
    payload: str | Mapping[str, Any],
    affected_object_name: str,
    context_id: int,
    report_content: str | None = None,
    object_type: ManagedObjectType = ManagedObjectType.SERVICE,
    report_time: TimeDescription | None = None,
    source_ref: str = "push://metrics",
) -> DiagContext:
    """网络推送入口：接收推送指标后生成诊断上下文。"""
    return start_investigation(
        context_id=context_id,
        symptom=ingest_push(
            payload=payload,
            affected_object_name=affected_object_name,
            report_content=report_content,
            object_type=object_type,
            report_time=report_time,
            source_ref=source_ref,
        ),
    )


def ingest_offline_file(
    path: str | Path,
    affected_object_name: str,
    report_content: str | None = None,
    object_type: ManagedObjectType = ManagedObjectType.SERVICE,
    report_time: TimeDescription | None = None,
) -> Symptom:
    """从离线文件或 RCAEval case 目录导入指标数据。"""
    file_path = Path(path)
    if file_path.is_dir():
        snapshot = read_metric_file(_select_metrics_file(file_path))
        if report_time is None:
            report_time = _case_report_time(file_path, snapshot)
    elif file_path.is_file():
        snapshot = read_metric_file(file_path)
        if report_time is None:
            report_time = snapshot.time_range()
    else:
        raise ValueError(f"离线指标路径不存在: {file_path}")

    return _adapt(
        snapshot=snapshot,
        affected_object_name=affected_object_name,
        report_content=report_content,
        object_type=object_type,
        report_time=report_time,
    )


def ingest_push(
    payload: str | Mapping[str, Any],
    affected_object_name: str,
    report_content: str | None = None,
    object_type: ManagedObjectType = ManagedObjectType.SERVICE,
    report_time: TimeDescription | None = None,
    source_ref: str = "push://metrics",
) -> Symptom:
    """从网络推送的指标文本或对象导入指标数据。"""
    if isinstance(payload, str):
        snapshot = read_metric_text(payload, source_ref)
    else:
        snapshot = read_metric_json(payload, source_ref)

    if report_time is None:
        report_time = snapshot.time_range()

    return _adapt(
        snapshot=snapshot,
        affected_object_name=affected_object_name,
        report_content=report_content,
        object_type=object_type,
        report_time=report_time,
    )


def ingest_snapshot(
    snapshot: MetricSnapshot,
    affected_object_name: str,
    report_content: str | None = None,
    object_type: ManagedObjectType = ManagedObjectType.SERVICE,
    report_time: TimeDescription | None = None,
) -> Symptom:
    """直接导入已经归一化的指标快照；供调用方在来源层完成解析后使用。"""
    if snapshot is None:
        raise ValueError("指标快照不能为空")
    return _adapt(
        snapshot=snapshot,
        affected_object_name=affected_object_name,
        report_content=report_content,
        object_type=object_type,
        report_time=report_time or snapshot.time_range(),
    )


def _adapt(
    snapshot: MetricSnapshot,
    affected_object_name: str,
    report_content: str | None,
    object_type: ManagedObjectType,
    report_time: TimeDescription,
) -> Symptom:
    """把快照和受影响实体交给 adapter，入口不参与转换细节。"""
    affected_object = ManagedObjectSnapshot.create(
        object_id=affected_object_name,
        object_type=object_type,
        name=affected_object_name,
    )
    return adapt_metric_snapshot(
        snapshot=snapshot,
        report_time=report_time,
        affected_object=affected_object,
        report_content=report_content,
        object_type=object_type,
    )


def _select_metrics_file(case_dir: Path) -> Path:
    """优先读 simple_data.csv（已换算指标），没有再读 data.csv（原始计数器）。"""
    for file_name in ("simple_data.csv", "data.csv"):
        candidate = case_dir / file_name
        if candidate.is_file():
            return candidate
    raise ValueError(f"指标目录缺少指标文件（simple_data.csv / data.csv）: {case_dir}")


def _case_report_time(case_dir: Path, snapshot: MetricSnapshot) -> TimeDescription:
    """离线 case 用 inject_time.txt 作为报告起点，快照末尾作为报告终点。"""
    inject_file = case_dir / "inject_time.txt"
    if not inject_file.is_file():
        raise ValueError(f"指标目录缺少 inject_time.txt，无法确定报告时间: {case_dir}")

    raw_inject_time = inject_file.read_text(encoding="utf-8").strip()
    try:
        inject_timestamp = float(raw_inject_time)
    except ValueError as error:
        raise ValueError(
            f"inject_time.txt 不是有效时间戳: {raw_inject_time!r}"
        ) from error

    report_start = datetime.fromtimestamp(inject_timestamp, tz=UTC)
    report_end = snapshot.time_range().end
    if report_end is None or report_end <= report_start:
        raise ValueError("注入时间必须在指标时间范围内")
    return TimeDescription(start=report_start, end=report_end)
