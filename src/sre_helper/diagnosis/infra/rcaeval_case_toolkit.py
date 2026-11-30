"""RCAEval case 数据读取工具。"""

import csv
import logging
import re
import statistics
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_FAULT_TOKENS = "f1|f2|f3|f4|f5|cpu|mem|disk|delay|loss|socket"
_METRIC_FILE_NAMES = (
    "simple_metrics.csv",
    "metrics.csv",
    "simple_data.csv",
    "data.csv",
)
_LOG_FILE_NAMES = ("logs.csv",)
_TRACE_FILE_NAMES = ("traces.csv",)
_SYSTEM_NAMES = {
    "ob": "Online Boutique",
    "ss": "Sock Shop",
    "tt": "Train Ticket",
}
_MAX_WINDOW_SECONDS = 3600


class RCAEvalCaseToolkit:
    """读取单个 RCAEval case，并按服务与时间窗过滤指标、日志和链路。"""

    def __init__(
        self, case_path: str | Path, standard_window_seconds: int = 600
    ) -> None:
        """加载并校验 RCAEval case 目录。"""
        self._case_path = Path(case_path).resolve()
        if not self._case_path.is_dir():
            raise ValueError(f"RCAEval case 目录不存在: {self._case_path}")
        if standard_window_seconds <= 0:
            raise ValueError("标准时间窗必须大于 0")

        (
            self._suite,
            self._system,
            self._service,
            self._fault,
            self._repetition,
        ) = _parse_case_identity(self._case_path)
        self._inject_time = _read_inject_time(self._case_path)
        self._standard_window_seconds = standard_window_seconds
        self._metric_file = _select_first_file(self._case_path, _METRIC_FILE_NAMES)
        self._log_file = _select_first_file(self._case_path, _LOG_FILE_NAMES)
        self._trace_file = _select_first_file(self._case_path, _TRACE_FILE_NAMES)
        self._metric_columns = (
            _read_metric_columns(self._metric_file)
            if self._metric_file is not None
            else ()
        )
        self._has_logs = self._log_file is not None and _has_data_rows(self._log_file)
        self._has_traces = self._trace_file is not None and _has_data_rows(
            self._trace_file
        )

    def describe_case(self) -> dict[str, Any]:
        """返回 case 概要；不暴露 root_cause/fault 等评测标签。"""
        available = []
        if self._metric_file is not None:
            available.append("metric")
        if self._has_logs:
            available.append("log")
        if self._has_traces:
            available.append("trace")
        return {
            "system": _SYSTEM_NAMES.get(self._system, self._system),
            "inject_time": self._inject_time,
            "standard_window": self._standard_window(),
            "available_signals": available,
            "candidate_services": self._candidate_services(),
            "candidate_indicators": list(self._metric_columns),
        }

    def list_metrics(self, service: str | None = None) -> list[str]:
        """列出指标名；service 为空时返回全部。"""
        if service is None:
            return list(self._metric_columns)
        return [
            name
            for name in self._metric_columns
            if _service_matches(_metric_service(name), service)
        ]

    def get_metric(
        self,
        name: str,
        start: int | None = None,
        end: int | None = None,
        points: int = 30,
    ) -> dict[str, Any]:
        """返回单指标在时间窗内的前后统计和分桶结果。"""
        if self._metric_file is None:
            raise ValueError("case 没有指标数据")
        if name not in self._metric_columns:
            raise ValueError(f"指标不存在: {name}")
        start_time, end_time = self._resolve_window(start, end)
        points = max(1, min(points, 120))

        samples: list[tuple[int, float]] = []
        with self._metric_file.open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            for row in reader:
                timestamp = _parse_epoch_seconds(row.get("time"))
                if timestamp is None or not start_time <= timestamp <= end_time:
                    continue
                value = _parse_float(row.get(name))
                if value is not None:
                    samples.append((timestamp, value))

        before = [value for ts, value in samples if ts < self._inject_time]
        after = [value for ts, value in samples if ts >= self._inject_time]
        return {
            "metric": name,
            "window": {"start": start_time, "end": end_time},
            "inject_time": self._inject_time,
            "before": _stats(before),
            "after": _stats(after),
            "buckets": _bucket_samples(samples, start_time, end_time, points),
        }

    def search_logs(
        self,
        pattern: str,
        service: str | None = None,
        start: int | None = None,
        end: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """按服务、时间窗和正则过滤日志，按消息模板聚合返回。"""
        if not self._has_logs or self._log_file is None:
            raise ValueError("case 没有日志数据")
        if len(pattern) > 200:
            raise ValueError("日志过滤表达式长度不能超过 200")
        start_time, end_time = self._resolve_window(start, end)
        regex = re.compile(pattern, re.IGNORECASE) if pattern else None
        limit = max(1, min(limit, 200))
        groups: dict[tuple[str, str], dict[str, Any]] = {}

        with self._log_file.open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            for row in reader:
                timestamp = _parse_log_timestamp(row, self._inject_time)
                if timestamp is None or not start_time <= timestamp <= end_time:
                    continue
                container = (row.get("container_name") or "").strip()
                if service is not None and not _service_matches(container, service):
                    continue
                message = (row.get("message") or "").strip()
                if regex is not None and regex.search(message) is None:
                    continue
                template = _mask_message(message)
                key = (container, template)
                group = groups.get(key)
                if group is None:
                    group = {
                        "template": template,
                        "container": container,
                        "count": 0,
                        "before_count": 0,
                        "after_count": 0,
                        "first_time": timestamp,
                        "last_time": timestamp,
                        "sample": message[:500],
                        "trace_ids": [],
                    }
                    groups[key] = group
                group["count"] += 1
                if timestamp < self._inject_time:
                    group["before_count"] += 1
                else:
                    group["after_count"] += 1
                group["first_time"] = min(group["first_time"], timestamp)
                group["last_time"] = max(group["last_time"], timestamp)
                for trace_id in _extract_trace_ids(message):
                    if trace_id not in group["trace_ids"]:
                        group["trace_ids"].append(trace_id)

        ordered = sorted(
            groups.values(), key=lambda item: int(item["count"]), reverse=True
        )[:limit]
        for item in ordered:
            item["first_time"] = _format_epoch(item["first_time"])
            item["last_time"] = _format_epoch(item["last_time"])
        return ordered

    def trace_summary(
        self,
        service: str | None = None,
        start: int | None = None,
        end: int | None = None,
        top_k: int = 20,
    ) -> list[dict[str, Any]]:
        """按服务/操作聚合 trace 的请求数、错误数与耗时分位数。"""
        if not self._has_traces or self._trace_file is None:
            raise ValueError("case 没有 trace 数据")
        start_time, end_time = self._resolve_window(start, end)
        top_k = max(1, min(top_k, 50))
        groups: dict[tuple[str, str], dict[str, Any]] = {}

        with self._trace_file.open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            for row in reader:
                timestamp = _parse_trace_timestamp(row)
                if timestamp is None or not start_time <= timestamp <= end_time:
                    continue
                service_name = (row.get("serviceName") or "").strip()
                if service is not None and not _service_matches(service_name, service):
                    continue
                operation = (
                    row.get("operationName") or row.get("methodName") or "unknown"
                ).strip()
                key = (service_name, operation)
                group = groups.get(key)
                if group is None:
                    group = {
                        "service": service_name,
                        "operation": operation,
                        "requests": 0,
                        "errors": 0,
                        "durations": [],
                    }
                    groups[key] = group
                group["requests"] += 1
                if _is_error_status(row.get("statusCode")):
                    group["errors"] += 1
                duration = _parse_float(row.get("duration"))
                if duration is not None:
                    group["durations"].append(duration)

        results: list[dict[str, Any]] = []
        for group in groups.values():
            durations = sorted(group.pop("durations"))
            group["p50_duration"] = _percentile(durations, 50)
            group["p90_duration"] = _percentile(durations, 90)
            group["duration_unit"] = "us"
            group["window"] = {"start": start_time, "end": end_time}
            results.append(group)
        results.sort(
            key=lambda item: (
                item["p90_duration"] is not None,
                item["p90_duration"] or 0,
            ),
            reverse=True,
        )
        return results[:top_k]

    def call_graph(self) -> list[dict[str, Any]]:
        """按 (traceID, spanID) 匹配 parentSpanID，统计服务调用关系。"""
        if not self._has_traces or self._trace_file is None:
            raise ValueError("case 没有 trace 数据")
        spans_by_trace: dict[str, dict[str, str]] = {}
        rows: list[tuple[str, str, str, str]] = []
        with self._trace_file.open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            for row in reader:
                trace_id = (row.get("traceID") or "").strip()
                span_id = (row.get("spanID") or "").strip()
                service_name = (row.get("serviceName") or "").strip()
                parent_span = (row.get("parentSpanID") or "").strip()
                if trace_id and span_id:
                    spans_by_trace.setdefault(trace_id, {})[span_id] = service_name
                rows.append((trace_id, span_id, parent_span, service_name))

        edges: dict[tuple[str, str], int] = {}
        for trace_id, _span_id, parent_span, service_name in rows:
            if not trace_id or not parent_span or not service_name:
                continue
            parent_service = spans_by_trace.get(trace_id, {}).get(parent_span)
            if parent_service and parent_service != service_name:
                edges[(parent_service, service_name)] = (
                    edges.get((parent_service, service_name), 0) + 1
                )
        return [
            {"caller": caller, "callee": callee, "calls": calls}
            for (caller, callee), calls in sorted(
                edges.items(), key=lambda item: item[1], reverse=True
            )
        ]

    def _window(self) -> tuple[int, int]:
        """返回以注入时间为中心的标准查询时间窗（秒）。"""
        return (
            self._inject_time - self._standard_window_seconds,
            self._inject_time + self._standard_window_seconds,
        )

    def _standard_window(self) -> dict[str, int]:
        """把标准查询时间窗格式化为 start/end 字典。"""
        start, end = self._window()
        return {"start": start, "end": end}

    def _resolve_window(self, start: int | None, end: int | None) -> tuple[int, int]:
        """解析查询时间窗：缺省取标准窗，并校验顺序与 1 小时上限。"""
        default_start, default_end = self._window()
        start_time = default_start if start is None else int(start)
        end_time = default_end if end is None else int(end)
        if start_time >= end_time:
            raise ValueError("查询起始时间必须早于结束时间")
        if end_time - start_time > _MAX_WINDOW_SECONDS:
            raise ValueError("查询时间窗不能超过 1 小时")
        return start_time, end_time

    def _candidate_services(self) -> list[str]:
        """从指标列名解析候选服务名并排序。"""
        services = {
            _metric_service(name)
            for name in self._metric_columns
            if _metric_service(name)
        }
        return sorted(services)


def _parse_case_identity(
    case_path: Path,
) -> tuple[str, str, str, str, str]:
    """解析 suite/system/service/fault/repetition；兼容本地嵌套与官方平铺目录。"""
    parts = case_path.parts
    suite = ""
    system = ""
    case_name = ""
    repetition = ""
    for index, part in enumerate(parts):
        local = re.fullmatch(r"RE([123])-(OB|SS|TT)", part, re.IGNORECASE)
        if local is not None:
            suite = f"re{local.group(1)}"
            system = local.group(2).lower()
            remainder = parts[index + 1 :]
            if remainder:
                case_name = remainder[0]
                repetition = remainder[1] if len(remainder) > 1 else ""
            break
    if not case_name:
        flat = re.fullmatch(
            rf"(re[123])(ob|ss|tt)_(.+)_({_FAULT_TOKENS})_(\d+)",
            case_path.name,
            re.IGNORECASE,
        )
        if flat is None:
            raise ValueError(f"无法解析 RCAEval case 目录名: {case_path.name}")
        suite = flat.group(1).lower()
        system = flat.group(2).lower()
        case_name = f"{flat.group(3)}_{flat.group(4)}"
        repetition = flat.group(5)

    named = re.fullmatch(rf"(.+)_({_FAULT_TOKENS})", case_name, re.IGNORECASE)
    if named is None:
        raise ValueError(f"无法解析 RCAEval case 名称: {case_name}")
    return suite, system, named.group(1), named.group(2).lower(), repetition


def _read_inject_time(case_path: Path) -> int:
    """读取 case 的 inject_time.txt，返回整数秒时间戳。"""
    inject_file = case_path / "inject_time.txt"
    if not inject_file.is_file():
        raise ValueError(f"case 缺少 inject_time.txt: {case_path}")
    raw = inject_file.read_text(encoding="utf-8-sig").strip()
    try:
        return int(float(raw))
    except ValueError as error:
        raise ValueError(f"inject_time.txt 不是有效时间戳: {raw!r}") from error


def _select_first_file(case_path: Path, names: tuple[str, ...]) -> Path | None:
    """按候选文件名返回 case 目录中第一个存在的文件。"""
    for name in names:
        candidate = case_path / name
        if candidate.is_file():
            return candidate
    return None


def _read_metric_columns(path: Path) -> tuple[str, ...]:
    """读取指标 CSV 表头，校验 time 列并返回指标列名。"""
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file)
        try:
            header = next(reader)
        except StopIteration as error:
            raise ValueError(f"指标文件为空: {path}") from error
    columns = tuple(cell.strip() for cell in header if cell.strip())
    if not columns or columns[0].lower() != "time":
        raise ValueError(f"指标文件第一列必须是 time: {path}")
    return columns[1:]


def _has_data_rows(path: Path) -> bool:
    """判断 CSV 除表头外是否至少有一行非空数据。"""
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file)
        next(reader, None)
        for row in reader:
            if any(cell.strip() for cell in row):
                return True
    return False


def _metric_service(name: str) -> str:
    """从 {service}_{metric} 形式的指标名解析服务名。"""
    return name.split("_", 1)[0] if "_" in name else ""


def _service_matches(candidate: str, expected: str) -> bool:
    """比较服务名，忽略大小写与连字符差异。"""
    candidate_text = candidate.strip().lower()
    expected_text = expected.strip().lower()
    if candidate_text == expected_text:
        return True
    return candidate_text.replace("-", "") == expected_text.replace("-", "")


def _parse_epoch_seconds(raw: Any) -> int | None:
    """把秒、毫秒或纳秒时间戳规范化为整数秒；非法值返回 None。"""
    if raw is None or not str(raw).strip():
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    if value > 1e15:
        value /= 1e9
    elif value > 1e12:
        value /= 1e3
    return int(value)


def _parse_log_timestamp(row: dict[str, Any], inject_time: int) -> int | None:
    """解析日志时间：优先纳秒时间戳，否则按 HH:MM[:SS] 结合注入日期。"""
    raw = row.get("timestamp")
    if raw is None or not str(raw).strip():
        raw = row.get("time")
        if raw is None:
            return None
        text = str(raw).strip()
        match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
        if match is None:
            return None
        base = datetime.fromtimestamp(inject_time, tz=UTC)
        return int(
            base.replace(
                hour=int(match.group(1)),
                minute=int(match.group(2)),
                second=int(match.group(3) or 0),
                microsecond=0,
            ).timestamp()
        )
    try:
        return int(float(str(raw).strip()) / 1_000_000_000)
    except ValueError:
        return None


def _parse_trace_timestamp(row: dict[str, Any]) -> int | None:
    """解析 trace 开始时间：优先 startTimeMillis，回退 time。"""
    raw = row.get("startTimeMillis")
    if raw is None or not str(raw).strip():
        return _parse_epoch_seconds(row.get("time"))
    try:
        return int(float(str(raw).strip()) / 1000)
    except ValueError:
        return None


def _parse_float(raw: Any) -> float | None:
    """解析浮点数；空值或非法值返回 None。"""
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(str(raw).strip())
    except ValueError:
        return None


def _stats(values: list[float]) -> dict[str, Any]:
    """计算一组数值的均值、最小、最大与样本数。"""
    if not values:
        return {"mean": None, "min": None, "max": None, "samples": 0}
    return {
        "mean": statistics.fmean(values),
        "min": min(values),
        "max": max(values),
        "samples": len(values),
    }


def _bucket_samples(
    samples: list[tuple[int, float]], start: int, end: int, points: int
) -> list[dict[str, Any]]:
    """把时间序列按等宽分桶，返回每桶均值、最大值与样本数。"""
    if not samples:
        return []
    width = max((end - start) / points, 1)
    buckets: list[dict[str, Any]] = []
    for index in range(points):
        bucket_start = start + index * width
        bucket_end = bucket_start + width
        values = [
            value
            for timestamp, value in samples
            if bucket_start <= timestamp < bucket_end
        ]
        if values:
            buckets.append(
                {
                    "start": int(bucket_start),
                    "end": int(bucket_end),
                    "mean": statistics.fmean(values),
                    "max": max(values),
                    "samples": len(values),
                }
            )
    return buckets


def _percentile(values: list[float], percentile: int) -> float | None:
    """按最近秩法计算分位数；空列表返回 None。"""
    if not values:
        return None
    index = max(0, min(len(values) - 1, int(len(values) * percentile / 100) - 1))
    return values[index]


def _format_epoch(value: int) -> str:
    """把整数秒时间戳格式化为 UTC ISO 字符串。"""
    return datetime.fromtimestamp(value, tz=UTC).isoformat()


def _mask_message(message: str) -> str:
    """把日志消息中的时间、ID 与数字替换为占位符，生成模板。"""
    text = re.sub(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?",
        "<TIMESTAMP>",
        message,
    )
    text = re.sub(r"\b[0-9a-fA-F]{16,32}\b", "<ID>", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\b", "<NUM>", text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_trace_ids(message: str) -> list[str]:
    """从日志消息中提取 16~32 位十六进制 trace ID。"""
    return re.findall(r"\b[0-9a-fA-F]{16,32}\b", message)


def _is_error_status(value: Any) -> bool:
    """判断 trace 状态码是否表示错误。"""
    text = str(value or "").strip().lower()
    if not text:
        return False
    return text not in {"0", "200", "ok", "success", "unset"}
