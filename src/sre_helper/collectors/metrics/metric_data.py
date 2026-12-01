"""指标快照模型与 CSV/JSON 读取。"""

import csv
import io
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from sre_helper.diagnosis.domain.time_description import TimeDescription, ensure_utc


@dataclass(frozen=True)
class MetricSnapshot:
    """一次采集得到的指标快照：时间轴 + 指标列。"""

    _timestamps: tuple[datetime, ...]  # 指标时间轴，严格升序
    _columns: tuple[
        tuple[str, tuple[float | None, ...]], ...
    ]  # 指标名与按时间轴对齐的取值；None 表示缺测
    _source_ref: str  # 原始数据引用前缀，用于按 evidence_id 回查

    @classmethod
    def create(
        cls,
        timestamps: Iterable[datetime],
        columns: Mapping[str, Iterable[float | None]],
        source_ref: str,
    ) -> Self:
        """创建指标快照：先校验时间与指标列对齐，再分配实例。"""
        if not source_ref or not source_ref.strip():
            raise ValueError("指标快照来源不能为空")

        normalized_timestamps = tuple(timestamps)
        for timestamp in normalized_timestamps:
            ensure_utc(timestamp, "指标时间")
        normalized_columns = tuple(
            (name.strip(), _normalize_values(values))
            for name, values in columns.items()
        )
        if not normalized_timestamps:
            raise ValueError("指标时间轴不能为空")
        if not normalized_columns:
            raise ValueError("指标快照不能没有指标列")
        if any(not name for name, _ in normalized_columns):
            raise ValueError("指标名不能为空")

        for previous, current in zip(
            normalized_timestamps, normalized_timestamps[1:], strict=False
        ):
            if previous >= current:
                raise ValueError("指标时间必须严格递增")

        names = [name for name, _ in normalized_columns]
        if len(set(names)) != len(names):
            raise ValueError("指标名不能重复")
        for name, values in normalized_columns:
            if len(values) != len(normalized_timestamps):
                raise ValueError(f"指标 {name} 的取值数量与时间轴不一致")

        return cls(
            _timestamps=normalized_timestamps,
            _columns=normalized_columns,
            _source_ref=source_ref.strip(),
        )

    def timestamps(self) -> tuple[datetime, ...]:
        """指标时间轴。"""
        return self._timestamps

    def columns(self) -> tuple[tuple[str, tuple[float | None, ...]], ...]:
        """指标名与按时间轴对齐的取值。"""
        return self._columns

    def source_ref(self) -> str:
        """原始数据引用前缀。"""
        return self._source_ref

    def time_range(self) -> TimeDescription:
        """指标快照覆盖的时间窗。"""
        if len(self._timestamps) == 1:
            return TimeDescription.only_start_time(self._timestamps[0])
        return TimeDescription(start=self._timestamps[0], end=self._timestamps[-1])


def read_metric_file(path: str | Path, source_ref: str | None = None) -> MetricSnapshot:
    """读取指标文件。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError(f"指标文件不存在: {file_path}")
    return read_metric_text(
        file_path.read_text(encoding="utf-8-sig"),
        source_ref or str(file_path),
    )


def read_metric_text(text: str, source_ref: str) -> MetricSnapshot:
    """读取指标文本；JSON 文本按推送格式解析，其余按 CSV 解析。"""
    if not text or not text.strip():
        raise ValueError("指标内容不能为空")
    if text.lstrip().startswith("{"):
        return read_metric_json(json.loads(text), source_ref)
    return _read_csv(text, source_ref)


def read_metric_json(payload: Mapping[str, Any], source_ref: str) -> MetricSnapshot:
    """读取推送指标：解析 timestamps 与 series 字段。"""
    if not isinstance(payload, Mapping):
        raise ValueError("推送指标必须是对象")

    raw_timestamps = payload.get("timestamps")
    raw_series = payload.get("series")
    if not isinstance(raw_timestamps, list) or not isinstance(raw_series, list):
        raise ValueError("推送指标必须包含 timestamps 与 series")

    timestamps = tuple(_parse_time(value) for value in raw_timestamps)
    columns: dict[str, list[float | None]] = {}
    for item in raw_series:
        if not isinstance(item, Mapping):
            raise ValueError("推送指标的 series 项必须是对象")
        name = item.get("name")
        values = item.get("values")
        if not isinstance(name, str) or not isinstance(values, list):
            raise ValueError("推送指标的 series 项必须包含 name 与 values")
        if name in columns:
            raise ValueError(f"指标名不能重复: {name}")
        columns[name] = values

    return MetricSnapshot.create(timestamps, columns, source_ref)


def _read_csv(text: str, source_ref: str) -> MetricSnapshot:
    """解析 CSV 指标文本为 MetricSnapshot；缺测值保留为 None。"""
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration as error:
        raise ValueError("指标内容为空") from error

    # 第一列固定是时间；后续同名的 time 列是导出冗余，读取时忽略
    header = [cell.strip() for cell in header]
    if not header or header[0].lower() != "time":
        raise ValueError("指标第一列必须是 time")

    metric_columns = [
        (index, name)
        for index, name in enumerate(header)
        if index > 0 and name and name.lower() != "time"
    ]
    if not metric_columns:
        raise ValueError("指标没有指标列")
    metric_names = [name for _, name in metric_columns]
    if len(set(metric_names)) != len(metric_names):
        raise ValueError("指标名不能重复")

    timestamps: list[datetime] = []
    columns: dict[str, list[float | None]] = {name: [] for name in metric_names}
    # 空行跳过；每个时间点必须能解析，缺测值用 None 占位
    for line_number, row in enumerate(reader, start=2):
        if not row or all(not cell.strip() for cell in row):
            continue
        timestamps.append(_parse_time(row[0], line_number))
        for index, name in metric_columns:
            raw_value = row[index].strip() if index < len(row) else ""
            columns[name].append(_parse_value(raw_value, name, line_number))

    return MetricSnapshot.create(timestamps, columns, source_ref)


def _normalize_values(values: Iterable[float | None]) -> tuple[float | None, ...]:
    """统一为 float | None，NaN/Inf 视作缺测。"""
    normalized = []
    for value in values:
        if value is None:
            normalized.append(None)
            continue
        number = float(value)
        normalized.append(number if math.isfinite(number) else None)
    return tuple(normalized)


def _parse_time(raw: Any, line_number: int | None = None) -> datetime:
    """解析 epoch 秒或 ISO 8601 时间，统一为 UTC。"""
    text = str(raw).strip()
    if not text:
        raise ValueError(
            f"时间不能为空（第 {line_number} 行）" if line_number else "时间不能为空"
        )

    try:
        timestamp = float(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"无法解析时间: {raw!r}") from error
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)

    return datetime.fromtimestamp(timestamp, tz=UTC)


def _parse_value(raw: str, name: str, line_number: int) -> float | None:
    """解析单个指标值；空串和非法数字分别处理。"""
    if raw == "":
        return None
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(
            f"指标 {name} 在第 {line_number} 行不是数值: {raw!r}"
        ) from error
    return value if math.isfinite(value) else None
