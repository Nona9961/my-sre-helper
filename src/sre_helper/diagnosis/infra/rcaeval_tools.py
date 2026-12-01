"""RCAEval case 的 AgentScope 工具封装。"""

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolBase, Toolkit

from sre_helper.diagnosis.domain.evidence import Evidence, SignalKind
from sre_helper.diagnosis.domain.managed_object_snapshot import (
    ManagedObjectSnapshot,
)
from sre_helper.diagnosis.domain.time_description import TimeDescription
from sre_helper.diagnosis.infra.rcaeval_case_toolkit import RCAEvalCaseToolkit
from sre_helper.managed_object.domain.managed_object import ManagedObjectType

logger = logging.getLogger(__name__)


class RCAEvalAgentToolkit:
    """把 RCAEvalCaseToolkit 包装成 AgentScope 只读工具，并记录工具证据。"""

    def __init__(self, case_path: str | Path) -> None:
        """加载 case 并构造只读工具集。"""
        self._case_path = Path(case_path).resolve()
        self._case = RCAEvalCaseToolkit(self._case_path)
        self._evidence: list[Evidence] = []
        self._tool_calls = 0
        self._toolkit = Toolkit(tools=self._build_tools())

    def toolkit(self) -> Toolkit:
        """返回可注入 Agent 的 AgentScope Toolkit。"""
        return self._toolkit

    def evidence(self) -> tuple[Evidence, ...]:
        """返回本次工具调用产生的全部 Evidence。"""
        return tuple(self._evidence)

    def tool_call_count(self) -> int:
        """返回本次会话的累计工具调用数。"""
        return self._tool_calls

    def _build_tools(self) -> list[ToolBase]:
        """构造工具函数并绑定参数 schema 与只读权限。"""

        async def describe_case() -> dict[str, Any]:
            """查看当前 case 的系统、注入时间、标准窗口、可用信号与候选服务。"""
            self._tool_calls += 1
            result = await self._call_case("describe_case", self._case.describe_case)
            self._record_meta(
                "meta:describe_case",
                f"{result.get('system')}，"
                f"可用信号 {len(result.get('available_signals', []))} 项，"
                f"候选服务 {len(result.get('candidate_services', []))} 个",
            )
            return result

        async def list_metrics(service: str | None = None) -> list[str]:
            """列出指标名；service 为空时列出全部指标。"""
            self._tool_calls += 1
            result = await self._call_case(
                "list_metrics", self._case.list_metrics, service
            )
            self._record_meta("meta:list_metrics", f"{len(result)} 个指标")
            return result

        async def get_metric(
            name: str,
            start: int | None = None,
            end: int | None = None,
            points: int = 30,
        ) -> dict[str, Any]:
            """查询单个指标在时间窗内的故障前后统计和分桶。"""
            self._tool_calls += 1
            result = await self._call_case(
                "get_metric", self._case.get_metric, name, start, end, points
            )
            self._record_metric(name, result)
            return result

        async def search_logs(
            pattern: str,
            service: str | None = None,
            start: int | None = None,
            end: int | None = None,
            limit: int = 20,
        ) -> list[dict[str, Any]]:
            """按服务、时间窗和正则过滤日志，按模板聚合返回。"""
            self._tool_calls += 1
            result = await self._call_case(
                "search_logs",
                self._case.search_logs,
                pattern,
                service,
                start,
                end,
                limit,
            )
            self._record_logs(pattern, service, start, end, result)
            return result

        async def trace_summary(
            service: str | None = None,
            start: int | None = None,
            end: int | None = None,
            top_k: int = 10,
        ) -> list[dict[str, Any]]:
            """按服务和操作汇总请求数、错误数与耗时分位数。"""
            self._tool_calls += 1
            result = await self._call_case(
                "trace_summary", self._case.trace_summary, service, start, end, top_k
            )
            self._record_trace(service, start, end, result)
            return result

        async def call_graph() -> list[dict[str, Any]]:
            """统计当前 case 中服务之间的调用关系。"""
            self._tool_calls += 1
            result = await self._call_case("call_graph", self._case.call_graph)
            self._record_call_graph(result)
            return result

        return [
            self._function_tool(describe_case, "describe_case"),
            self._function_tool(list_metrics, "list_metrics"),
            self._function_tool(get_metric, "get_metric"),
            self._function_tool(search_logs, "search_logs"),
            self._function_tool(trace_summary, "trace_summary"),
            self._function_tool(call_graph, "call_graph"),
        ]

    async def _call_case(
        self, tool_name: str, func: Callable[..., Any], *args: Any
    ) -> Any:
        """在线程中执行阻塞的 case 读取，并记录开始与结束日志。"""
        started = time.monotonic()
        logger.info("工具调用开始：%s（参数=%s）", tool_name, _preview_args(args))
        try:
            return await asyncio.to_thread(func, *args)
        finally:
            logger.info(
                "工具调用结束：%s，耗时=%.3fs",
                tool_name,
                time.monotonic() - started,
            )

    @staticmethod
    def _function_tool(func: Any, name: str) -> FunctionTool:
        """创建自动放行的只读 FunctionTool。"""
        return FunctionTool(
            func,
            name=name,
            is_read_only=True,
            is_concurrency_safe=False,
            permission=PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message="只读诊断工具，自动允许",
            ),
        )

    def _record_meta(self, signal: str, value: str) -> None:
        """把元数据工具结果记录为一条 meta Evidence。"""
        start, end = self._case_window(None, None)
        self._record(
            signal_kind=SignalKind.META,
            signal=signal,
            service=self._case_name(),
            start=start,
            end=end,
            value=value,
            deviation="元数据",
            signature=f"meta|{signal}|{start}|{end}",
            raw_ref=f"rcaeval://{self._case_name()}/meta?tool={quote(signal)}",
        )

    def _record_metric(self, name: str, result: dict[str, Any]) -> None:
        """把一次 get_metric 结果记录为一条 metric Evidence。"""
        window = result["window"]
        start = int(window["start"])
        end = int(window["end"])
        before = result["before"]
        after = result["after"]
        service = name.split("_", 1)[0] if "_" in name else self._case_name()
        value = (
            f"故障前均值={_format_number(before['mean'])}，"
            f"故障后均值={_format_number(after['mean'])}，"
            f"样本={before['samples']}/{after['samples']}"
        )
        deviation = _format_deviation(before["mean"], after["mean"])
        self._record(
            signal_kind=SignalKind.METRIC,
            signal=name,
            service=service,
            start=start,
            end=end,
            value=value,
            deviation=deviation,
            signature=f"{service}|{name}|{start}|{end}",
            raw_ref=(
                f"rcaeval://{self._case_name()}/metrics.csv"
                f"?metric={quote(name)}&start={start}&end={end}"
            ),
        )

    def _record_logs(
        self,
        pattern: str,
        service: str | None,
        start: int | None,
        end: int | None,
        items: list[dict[str, Any]],
    ) -> None:
        """把一次 search_logs 结果记录为一条 log Evidence。"""
        start_time, end_time = self._case_window(start, end)
        before = sum(int(item["before_count"]) for item in items)
        after = sum(int(item["after_count"]) for item in items)
        value = (
            f"{len(items)} 个模板，故障前 {before} 条，故障后 {after} 条"
            if items
            else "0 条匹配"
        )
        self._record(
            signal_kind=SignalKind.LOG,
            signal="log:search",
            service=service or self._case_name(),
            start=start_time,
            end=end_time,
            value=value,
            deviation=f"故障后 {after} 条，故障前 {before} 条",
            signature=f"log|{service or ''}|{pattern}|{start_time}|{end_time}",
            raw_ref=(
                f"rcaeval://{self._case_name()}/logs.csv"
                f"?pattern={quote(pattern)}&service={quote(service or '')}"
                f"&start={start_time}&end={end_time}"
            ),
        )

    def _record_trace(
        self,
        service: str | None,
        start: int | None,
        end: int | None,
        items: list[dict[str, Any]],
    ) -> None:
        """把一次 trace_summary 结果记录为一条 trace Evidence。"""
        start_time, end_time = self._case_window(start, end)
        requests = sum(int(item["requests"]) for item in items)
        errors = sum(int(item["errors"]) for item in items)
        value = f"{len(items)} 个服务/操作，请求 {requests}，错误 {errors}"
        self._record(
            signal_kind=SignalKind.TRACE,
            signal="trace:summary",
            service=service or self._case_name(),
            start=start_time,
            end=end_time,
            value=value,
            deviation=f"错误请求 {errors} 个",
            signature=f"trace|{service or ''}|{start_time}|{end_time}",
            raw_ref=(
                f"rcaeval://{self._case_name()}/traces.csv"
                f"?service={quote(service or '')}"
                f"&start={start_time}&end={end_time}"
            ),
        )

    def _record_call_graph(self, edges: list[dict[str, Any]]) -> None:
        """把一次 call_graph 结果记录为一条 trace Evidence。"""
        start_time, end_time = self._case_window(None, None)
        self._record(
            signal_kind=SignalKind.TRACE,
            signal="trace:call_graph",
            service=self._case_name(),
            start=start_time,
            end=end_time,
            value=f"{len(edges)} 条服务调用边",
            deviation="无",
            signature=f"trace|call_graph|{start_time}|{end_time}",
            raw_ref=f"rcaeval://{self._case_name()}/traces.csv?view=call_graph",
        )

    def _record(
        self,
        signal_kind: SignalKind,
        signal: str,
        service: str,
        start: int,
        end: int,
        value: str,
        deviation: str,
        signature: str,
        raw_ref: str,
    ) -> None:
        """创建并登记一条 Evidence；相同 evidence_id 不重复登记。"""
        evidence_id = _evidence_id(
            self._case_name(), signal_kind.value, signal, start, end, signature
        )
        if any(item.evidence_id() == evidence_id for item in self._evidence):
            return
        entity = ManagedObjectSnapshot.create(
            object_id=service,
            object_type=ManagedObjectType.SERVICE,
            name=service,
        )
        self._evidence.append(
            Evidence.create(
                evidence_id=evidence_id,
                possibly_affected_entity=entity,
                signal_kind=signal_kind,
                signal=signal,
                time_window=TimeDescription(
                    start=datetime.fromtimestamp(start, tz=UTC),
                    end=datetime.fromtimestamp(end, tz=UTC),
                ),
                value=value,
                deviation=deviation,
                signature=signature,
                raw_ref=raw_ref,
                labels=(("service", service),),
            )
        )

    def _case_name(self) -> str:
        """返回当前 case 目录名，用作证据来源标识。"""
        return self._case_path.name

    def _case_window(self, start: int | None, end: int | None) -> tuple[int, int]:
        """解析查询窗口；未显式指定时使用 case 标准窗口。"""
        if start is None or end is None:
            window = self._case.describe_case()["standard_window"]
            return int(window["start"]), int(window["end"])
        return int(start), int(end)


def _evidence_id(
    case_name: str,
    signal_kind: str,
    signal: str,
    start: int,
    end: int,
    signature: str,
) -> str:
    """按 case、信号与时间窗生成稳定的证据 ID。"""
    fingerprint = f"{case_name}|{signal_kind}|{signal}|{start}|{end}|{signature}"
    return "ev-" + hashlib.sha1(fingerprint.encode("utf-8")).hexdigest()[:16]


def _format_number(value: float | None) -> str:
    """格式化数值；None 显示为无数据。"""
    if value is None:
        return "无数据"
    return f"{value:.6g}"


def _preview_args(args: tuple[Any, ...]) -> str:
    """截断工具参数日志，避免长文本刷屏。"""
    text = ", ".join(repr(value)[:80] for value in args)
    return text[:200]


def _format_deviation(before: float | None, after: float | None) -> str:
    """格式化故障前后均值偏离描述。"""
    if before is None or after is None:
        return "基线或窗口数据缺失"
    return f"故障前均值 {_format_number(before)}，故障后均值 {_format_number(after)}"
