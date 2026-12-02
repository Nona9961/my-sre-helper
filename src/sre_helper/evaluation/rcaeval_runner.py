"""RCAEval 离线评测 runner：批量调查并汇总诊断指标。"""

import argparse
import asyncio
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from sre_helper.collectors.metrics.metric_entry import ingest_offline_file
from sre_helper.diagnosis.application.investigation import InvestigationResult
from sre_helper.diagnosis.domain.conclusion import Conclusion
from sre_helper.evaluation.rcaeval_service_factory import (
    create_rcaeval_investigation_service,
)

logger = logging.getLogger(__name__)

_FAULTS = "f1|f2|f3|f4|f5|cpu|mem|disk|delay|loss|socket"
_SYSTEM_PATTERN = re.compile(r"RE([123])-(OB|SS|TT)", re.IGNORECASE)
_CASE_NAME_PATTERN = re.compile(rf"(.+)_({_FAULTS})", re.IGNORECASE)
_FLAT_CASE_PATTERN = re.compile(
    rf"re([123])(ob|ss|tt)_(.+)_({_FAULTS})_(\d+)", re.IGNORECASE
)


@dataclass(frozen=True)
class CaseIdentity:
    """RCAEval case 的目录身份与 ground truth 实体。"""

    suite: str
    system: str
    service: str
    fault: str
    repetition: str


@dataclass(frozen=True)
class CaseResult:
    """单个 case 的调查结果与评测判定。"""

    case: str
    suite: str
    system: str
    service: str
    fault: str
    repetition: str
    status: str
    root_causes: tuple[str, ...]
    root_cause_entities: tuple[str, ...]
    root_cause_entity_ids: tuple[str, ...]
    recommended_actions: tuple[str, ...]
    root_cause_hit: bool
    primary_root_cause: str | None
    primary_root_cause_entity: str | None
    primary_root_cause_hit: bool | None
    evidence_traceable: bool | None
    tool_calls: int
    duration_seconds: float
    context_tokens: int
    total_tokens: int
    budget_exhausted: bool
    synthesis_fallback: bool
    error: str | None = None


@dataclass(frozen=True)
class EvaluationSummary:
    """一次评测运行的汇总指标。"""

    total: int
    completed: int
    errors: int
    root_cause_hit_rate: float
    primary_root_cause_hit_rate: float | None
    evidence_traceability_rate: float | None
    average_tool_calls: float
    average_duration_seconds: float
    total_context_tokens: int
    total_tokens: int
    results: tuple[CaseResult, ...]


def discover_cases(data_root: Path) -> list[Path]:
    """发现数据根目录下所有含 inject_time.txt 的 case 目录。"""
    if not data_root.is_dir():
        raise ValueError(f"评测数据根目录不存在: {data_root}")
    cases = sorted({path.parent for path in data_root.rglob("inject_time.txt")})
    if not cases:
        raise ValueError(f"评测数据根目录下没有 case: {data_root}")
    return cases


def _identity(case_dir: Path) -> CaseIdentity:
    """从目录结构或目录名解析 suite/system/service/fault/repetition。"""
    suite = "unknown"
    system = "unknown"
    for part in case_dir.parts:
        matched = _SYSTEM_PATTERN.fullmatch(part)
        if matched is not None:
            suite = f"re{matched.group(1)}"
            system = matched.group(2).lower()
            break

    name = case_dir.name
    repetition = ""
    if re.fullmatch(r"\d+", name):
        repetition = name
        name = case_dir.parent.name

    flat = _FLAT_CASE_PATTERN.fullmatch(name)
    if flat is not None:
        suite = f"re{flat.group(1)}"
        system = flat.group(2).lower()
        name = flat.group(3)
        fault = flat.group(4).lower()
        repetition = flat.group(5)
    else:
        matched = _CASE_NAME_PATTERN.fullmatch(name)
        if matched is None:
            raise ValueError(f"无法解析 RCAEval case 名称: {case_dir}")
        name = matched.group(1)
        fault = matched.group(2).lower()

    return CaseIdentity(
        suite=suite,
        system=system,
        service=name,
        fault=fault,
        repetition=repetition,
    )


def _traceability(conclusion: Conclusion, result: InvestigationResult) -> bool | None:
    """判断候选根因引用的 evidence_id 是否都能在本次调查中回查。"""
    root_causes = conclusion.root_causes()
    if not root_causes:
        return None
    known_ids = {item.evidence_id() for item in result.context.evidences()}
    for hypothesis in result.context.hypotheses():
        known_ids.update(item.evidence_id() for item in hypothesis.evidence())
        known_ids.add(hypothesis.source_anomaly().evidence_id())
    return all(
        bool(item.evidence_ids())
        and all(evidence_id in known_ids for evidence_id in item.evidence_ids())
        for item in root_causes
    )


async def run_case(case_dir: Path, index: int, data_root: Path) -> CaseResult:
    """执行单个 RCAEval case 并返回评测结果；异常记录为 error。"""
    identity = _identity(case_dir)
    case_key = str(case_dir.relative_to(data_root))
    try:
        symptom = ingest_offline_file(
            path=case_dir,
            affected_object_name=identity.service,
            report_content=f"{identity.service} 出现 {identity.fault} 异常",
        )
        service = create_rcaeval_investigation_service(case_dir)
        result = await service.investigate(context_id=index, symptom=symptom)
    except Exception as error:
        logger.exception("评测 case 失败: %s", case_dir)
        return CaseResult(
            case=case_key,
            suite=identity.suite,
            system=identity.system,
            service=identity.service,
            fault=identity.fault,
            repetition=identity.repetition,
            status="error",
            root_causes=(),
            root_cause_entities=(),
            root_cause_entity_ids=(),
            recommended_actions=(),
            root_cause_hit=False,
            primary_root_cause=None,
            primary_root_cause_entity=None,
            primary_root_cause_hit=None,
            evidence_traceable=None,
            tool_calls=0,
            duration_seconds=0.0,
            context_tokens=0,
            total_tokens=0,
            budget_exhausted=False,
            synthesis_fallback=False,
            error=f"{type(error).__name__}: {error}",
        )

    conclusion = result.conclusion
    root_causes = tuple(item.statement() for item in conclusion.root_causes())
    root_cause_entities = tuple(
        dict.fromkeys(item.entity().name() for item in conclusion.root_causes())
    )
    root_cause_entity_ids = tuple(
        dict.fromkeys(item.entity().object_id() for item in conclusion.root_causes())
    )
    hit = any(
        item.entity().name() == identity.service
        or item.entity().object_id() == identity.service
        for item in conclusion.root_causes()
    )
    primary = conclusion.primary_root_cause()
    primary_statement = primary.statement() if primary is not None else None
    primary_entity = primary.entity().name() if primary is not None else None
    primary_hit = None
    if primary is not None:
        primary_hit = (
            primary.entity().name() == identity.service
            or primary.entity().object_id() == identity.service
        )
    return CaseResult(
        case=case_key,
        suite=identity.suite,
        system=identity.system,
        service=identity.service,
        fault=identity.fault,
        repetition=identity.repetition,
        status=result.context.status().value,
        root_causes=root_causes,
        root_cause_entities=root_cause_entities,
        root_cause_entity_ids=root_cause_entity_ids,
        recommended_actions=conclusion.recommended_actions(),
        root_cause_hit=hit,
        primary_root_cause=primary_statement,
        primary_root_cause_entity=primary_entity,
        primary_root_cause_hit=primary_hit,
        evidence_traceable=_traceability(conclusion, result),
        tool_calls=result.tool_calls,
        synthesis_fallback=result.synthesis_fallback,
        duration_seconds=result.duration_seconds,
        context_tokens=result.context_tokens,
        total_tokens=result.total_tokens,
        budget_exhausted=result.budget_exhausted,
    )


def summarize(results: Sequence[CaseResult]) -> EvaluationSummary:
    """汇总 case 结果：命中率、可回溯率、平均工具调用与耗时。"""
    evaluated = [result for result in results if result.error is None]
    hit_count = sum(1 for result in evaluated if result.root_cause_hit)
    traceable = [
        result for result in evaluated if result.evidence_traceable is not None
    ]
    primary_evaluated = [
        result for result in evaluated if result.primary_root_cause_hit is not None
    ]
    return EvaluationSummary(
        total=len(results),
        completed=sum(1 for result in results if result.status == "concluded"),
        errors=sum(1 for result in results if result.error is not None),
        root_cause_hit_rate=(hit_count / len(evaluated) if evaluated else 0.0),
        primary_root_cause_hit_rate=(
            sum(1 for result in primary_evaluated if result.primary_root_cause_hit)
            / len(primary_evaluated)
            if primary_evaluated
            else None
        ),
        evidence_traceability_rate=(
            sum(1 for result in traceable if result.evidence_traceable) / len(traceable)
            if traceable
            else None
        ),
        average_tool_calls=(
            sum(result.tool_calls for result in evaluated) / len(evaluated)
            if evaluated
            else 0.0
        ),
        average_duration_seconds=(
            sum(result.duration_seconds for result in evaluated) / len(evaluated)
            if evaluated
            else 0.0
        ),
        total_context_tokens=sum(result.context_tokens for result in evaluated),
        total_tokens=sum(result.total_tokens for result in evaluated),
        results=tuple(results),
    )


def _render_markdown(summary: EvaluationSummary) -> str:
    """把汇总指标渲染为可贴进报告的 Markdown。"""
    traceability = (
        f"{summary.evidence_traceability_rate:.2%}"
        if summary.evidence_traceability_rate is not None
        else "N/A（无候选根因）"
    )
    primary_hit = (
        f"{summary.primary_root_cause_hit_rate:.2%}"
        if summary.primary_root_cause_hit_rate is not None
        else "N/A（无主根因）"
    )
    lines = [
        "# RCAEval 评测报告",
        "",
        f"- case 总数：{summary.total}",
        f"- 已完成：{summary.completed}",
        f"- 失败：{summary.errors}",
        f"- 根因实体命中率：{summary.root_cause_hit_rate:.2%}",
        f"- 主根因命中率：{primary_hit}",
        f"- 证据可回溯率：{traceability}",
        f"- 平均工具调用数：{summary.average_tool_calls:.2f}",
        f"- 平均耗时：{summary.average_duration_seconds:.2f}s",
        f"- 总上下文 token：{summary.total_context_tokens}",
        f"- 总 token（含分析与验证）：{summary.total_tokens}",
    ]
    for result in summary.results:
        lines.extend(
            [
                "",
                f"## {result.case}",
                f"- 状态：{result.status}",
                f"- 根因命中：{'是' if result.root_cause_hit else '否'}",
                f"- 主根因：{result.primary_root_cause or '无'}",
                "- 建议动作：",
            ]
        )
        if result.recommended_actions:
            lines.extend(f"  - {action}" for action in result.recommended_actions)
        else:
            lines.append("  - 无")
        if result.error is not None:
            lines.append(f"- 错误：{result.error}")

    failures = [result for result in summary.results if result.error is not None]
    if failures:
        lines.extend(["", "## 失败 case", ""])
        for result in failures:
            lines.append(f"- {result.case}: {result.error}")
    return "\n".join(lines)


async def _run_all(cases: Sequence[Path], data_root: Path) -> list[CaseResult]:
    """顺序执行所有 case；每完成一个记录一条日志。"""
    results: list[CaseResult] = []
    for index, case_dir in enumerate(cases, start=1):
        logger.info("开始评测 case %d/%d: %s", index, len(cases), case_dir)
        results.append(await run_case(case_dir, index, data_root))
    return results


def _build_parser() -> argparse.ArgumentParser:
    """构造评测命令行参数。"""
    parser = argparse.ArgumentParser(description="RCAEval 离线评测")
    parser.add_argument("--data-root", type=Path, default=Path("datas"))
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 个 case")
    parser.add_argument(
        "--case", type=str, default=None, help="只跑路径包含该子串的 case"
    )
    parser.add_argument("--output", type=Path, default=Path("eval_report.json"))
    parser.add_argument(
        "--dry-run", action="store_true", help="只列出 case，不调用模型"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口。"""
    args = _build_parser().parse_args(argv)
    cases = discover_cases(args.data_root)
    if args.case is not None:
        cases = [case for case in cases if args.case in str(case)]
    if args.limit is not None:
        cases = cases[: args.limit]
    if args.dry_run:
        for case in cases:
            identity = _identity(case)
            print(
                f"{case.relative_to(args.data_root)}: "
                f"{identity.system}/{identity.service}/{identity.fault}"
            )
        print(f"共发现 {len(cases)} 个 case")
        return 0

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    results = asyncio.run(_run_all(cases, args.data_root))
    summary = summarize(results)
    args.output.write_text(
        json.dumps(asdict(summary), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(_render_markdown(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
