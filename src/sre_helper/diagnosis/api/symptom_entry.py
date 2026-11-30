"""症状入口：自然语言提问与事件推送的归一化。"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sre_helper.diagnosis.domain.diag_context import DiagContext
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot
from sre_helper.diagnosis.domain.symptom import ReportChannel, Symptom
from sre_helper.diagnosis.domain.time_description import TimeDescription
from sre_helper.managed_object.domain.managed_object import ManagedObjectType

_UNKNOWN_ENTITY = "unknown"
_DEFAULT_EVENT_CONTENT = "收到事件通知"


class LowInformationProbe(Protocol):
    """低信息量事件的一次探测；具体实现由采集接入域提供。"""

    async def probe(self, target: str | None) -> Evidence | None:
        """探测目标是否存活；无可用目标时返回 None。"""
        ...


@dataclass(frozen=True)
class ClarificationRequest:
    """缺必填锚点时的反问；不创建诊断上下文。"""

    missing_fields: tuple[str, ...]
    question: str
    original_input: str


@dataclass(frozen=True)
class EventIngestionResult:
    """事件入口的归一化结果。"""

    context: DiagContext
    low_information: bool
    probe_attempted: bool
    probe_evidence: Evidence | None


def open_natural_investigation(
    context_id: int,
    report_content: str,
    *,
    affected_object_name: str | None = None,
    object_type: ManagedObjectType | None = None,
    report_time: TimeDescription | None = None,
    create_time: datetime | None = None,
) -> DiagContext | ClarificationRequest:
    """自然语言入口：锚点齐全时创建 created 状态上下文，缺字段时只反问。"""
    _ensure_context_id(context_id)
    missing: list[str] = []
    if not report_content or not report_content.strip():
        missing.append("症状描述")
    if affected_object_name is None or not affected_object_name.strip():
        missing.append("受影响实体")
    if report_time is None:
        missing.append("时间窗")
    if missing:
        return ClarificationRequest(
            missing_fields=tuple(missing),
            question="请补充" + "、".join(missing) + "后再启动调查。",
            original_input=report_content,
        )

    # missing 为空时三个必填锚点必然齐全；显式断言用于类型收窄。
    assert report_time is not None
    assert affected_object_name is not None

    symptom = Symptom.create(
        report_content=report_content,
        time_description=report_time,
        report_channel=ReportChannel.NATURAL,
        managed_object_snapshot=ManagedObjectSnapshot.create(
            object_id=affected_object_name,
            object_type=object_type or ManagedObjectType.SERVICE,
            name=affected_object_name,
        ),
    )
    return DiagContext(
        context_id=context_id,
        symptom=symptom,
        create_time=create_time or datetime.now(UTC),
    )


async def ingest_event(
    context_id: int,
    payload: Mapping[str, Any] | str,
    *,
    probe: LowInformationProbe | None = None,
    create_time: datetime | None = None,
) -> EventIngestionResult:
    """事件入口：自动开调查；缺锚点时记低信息量症状并只做一次探测。"""
    _ensure_context_id(context_id)
    now = create_time or datetime.now(UTC)
    fields = _parse_event(payload)
    low_information = fields.entity_name is None or fields.report_time is None

    if low_information and probe is None:
        raise ValueError("低信息量事件必须提供探测端口")
    probe_evidence: Evidence | None = None
    if low_information and probe is not None:
        probe_evidence = await probe.probe(fields.endpoint)

    symptom = Symptom.create(
        report_content=fields.report_content,
        time_description=fields.report_time or TimeDescription.only_start_time(now),
        report_channel=fields.report_channel,
        managed_object_snapshot=ManagedObjectSnapshot.create(
            object_id=fields.entity_name or _UNKNOWN_ENTITY,
            object_type=fields.object_type,
            name=fields.entity_name or "未知实体",
        ),
        evidences=(probe_evidence,) if probe_evidence is not None else (),
    )
    return EventIngestionResult(
        context=DiagContext(
            context_id=context_id,
            symptom=symptom,
            create_time=now,
        ),
        low_information=low_information,
        probe_attempted=low_information,
        probe_evidence=probe_evidence,
    )


@dataclass(frozen=True)
class _EventFields:
    """事件载荷解析后的中间字段。"""

    report_content: str
    report_channel: ReportChannel
    report_time: TimeDescription | None
    entity_name: str | None
    object_type: ManagedObjectType
    endpoint: str | None


def _parse_event(payload: Mapping[str, Any] | str) -> _EventFields:
    """把字符串或映射载荷解析为入口字段；缺失锚点保持为 None。"""
    if isinstance(payload, str):
        return _EventFields(
            report_content=payload.strip() or _DEFAULT_EVENT_CONTENT,
            report_channel=ReportChannel.LOG,
            report_time=None,
            entity_name=None,
            object_type=ManagedObjectType.SERVICE,
            endpoint=None,
        )
    if not isinstance(payload, Mapping):
        raise ValueError("事件载荷必须是字符串或映射")

    channel_text = (
        _first_text(payload, ("channel", "report_channel", "source")) or "log"
    )
    try:
        report_channel = ReportChannel(channel_text.strip().lower())
    except ValueError as error:
        raise ValueError(f"事件报告渠道非法: {channel_text!r}") from error
    if report_channel is ReportChannel.NATURAL:
        raise ValueError("事件入口的报告渠道只能是 log 或 metric")

    object_type_text = _first_text(payload, ("object_type", "entity_type"))
    object_type = (
        ManagedObjectType(object_type_text.strip().lower())
        if object_type_text
        else ManagedObjectType.SERVICE
    )
    report_time = _parse_report_time(payload)
    return _EventFields(
        report_content=_event_content(payload),
        report_channel=report_channel,
        report_time=report_time,
        entity_name=_first_text(
            payload,
            (
                "affected_object_name",
                "entity",
                "service",
                "object_name",
                "target_service",
            ),
        ),
        object_type=object_type,
        endpoint=_first_text(payload, ("endpoint", "target", "url")),
    )


def _event_content(payload: Mapping[str, Any]) -> str:
    """事件内容保留原始载荷；字符串载荷直接使用原文。"""
    return json.dumps(payload, ensure_ascii=False, default=str, sort_keys=True)


def _parse_report_time(payload: Mapping[str, Any]) -> TimeDescription | None:
    """解析事件时间窗：支持 TimeDescription、window 映射、start/end 或时间戳。"""
    for key in ("report_time", "time_window", "window"):
        value = payload.get(key)
        if isinstance(value, TimeDescription):
            return value
        if isinstance(value, Mapping):
            start = _parse_datetime(value.get("start"))
            end = _parse_datetime(value.get("end"))
            if start is not None:
                return TimeDescription(start=start, end=end)
    start = _parse_datetime(
        payload.get("start") or payload.get("start_time") or payload.get("timestamp")
    )
    end = _parse_datetime(payload.get("end") or payload.get("end_time"))
    if start is None:
        return None
    return TimeDescription(start=start, end=end)


def _parse_datetime(value: Any) -> datetime | None:
    """解析 datetime、epoch 秒/毫秒/纳秒或 ISO 字符串为 UTC 时间。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if isinstance(value, bool):
        raise ValueError(f"无法解析事件时间: {value!r}")
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 1e15:
            timestamp /= 1e9
        elif timestamp > 1e12:
            timestamp /= 1e3
        return datetime.fromtimestamp(timestamp, tz=UTC)
    if isinstance(value, str):
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                return _parse_datetime(float(text))
            except ValueError as error:
                raise ValueError(f"无法解析事件时间: {value!r}") from error
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    raise ValueError(f"无法解析事件时间: {value!r}")


def _first_text(payload: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    """按候选键取第一个非空文本值。"""
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _ensure_context_id(context_id: int) -> None:
    """校验诊断上下文 ID 为正整数。"""
    if context_id <= 0:
        raise ValueError("诊断上下文 ID 必须大于 0")
