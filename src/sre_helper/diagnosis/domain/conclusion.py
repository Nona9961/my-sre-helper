"""诊断结论值对象与简报渲染。"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self

from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.hypothesis import Hypothesis
from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot


@dataclass(frozen=True)
class CandidateRootCause:
    """由 supported 假设派生的候选根因。"""

    _statement: str  # 根因假设陈述
    _entity: ManagedObjectSnapshot  # 根因涉及的实体快照
    _confidence: float  # 假设置信度，0~1
    _evidence_ids: tuple[str, ...]  # 支撑该根因的证据引用

    @classmethod
    def create(
        cls,
        statement: str,
        entity: ManagedObjectSnapshot,
        confidence: float,
        evidence_ids: Iterable[str],
    ) -> Self:
        """创建候选根因：先校验陈述、实体、置信度与证据引用。"""
        if not statement or not statement.strip():
            raise ValueError("候选根因陈述不能为空")
        if entity is None:
            raise ValueError("候选根因实体不能为空")
        if not 0 <= confidence <= 1:
            raise ValueError("候选根因置信度必须在 0 到 1 之间")
        normalized_ids = tuple(
            dict.fromkeys(
                evidence_id.strip()
                for evidence_id in evidence_ids
                if evidence_id and evidence_id.strip()
            )
        )
        if not normalized_ids:
            raise ValueError("候选根因必须引用至少一个证据")

        return cls(
            _statement=statement.strip(),
            _entity=entity,
            _confidence=float(confidence),
            _evidence_ids=normalized_ids,
        )

    def statement(self) -> str:
        """根因假设陈述。"""
        return self._statement

    def entity(self) -> ManagedObjectSnapshot:
        """根因涉及实体快照。"""
        return self._entity

    def confidence(self) -> float:
        """根因置信度。"""
        return self._confidence

    def evidence_ids(self) -> tuple[str, ...]:
        """支撑该根因的证据引用。"""
        return self._evidence_ids


@dataclass(frozen=True)
class Conclusion:
    """由诊断上下文派生的结构化结论，不单独落库。"""

    _anomalies: tuple[Evidence, ...]  # 已定位异常
    _hypotheses: tuple[Hypothesis, ...]  # 全部假设
    _root_causes: tuple[CandidateRootCause, ...]  # 有序候选根因
    _recommended_actions: tuple[str, ...]  # 建议动作
    _confidence: float  # 整体置信度
    _unresolved: tuple[Hypothesis, ...]  # 未排除假设

    @classmethod
    def create(
        cls,
        anomalies: Iterable[Evidence],
        hypotheses: Iterable[Hypothesis],
        root_causes: Iterable[CandidateRootCause],
        recommended_actions: Iterable[str],
        confidence: float,
        unresolved: Iterable[Hypothesis],
    ) -> Self:
        """创建结论：校验集合元素与置信度。"""
        normalized_anomalies = tuple(anomalies)
        normalized_hypotheses = tuple(hypotheses)
        normalized_root_causes = tuple(root_causes)
        normalized_unresolved = tuple(unresolved)
        if any(item is None for item in normalized_anomalies):
            raise ValueError("结论中的异常不能为空")
        if any(item is None for item in normalized_hypotheses):
            raise ValueError("结论中的假设不能为空")
        if any(item is None for item in normalized_root_causes):
            raise ValueError("结论中的候选根因不能为空")
        if any(item is None for item in normalized_unresolved):
            raise ValueError("结论中的未排除项不能为空")
        if not 0 <= confidence <= 1:
            raise ValueError("整体置信度必须在 0 到 1 之间")

        normalized_actions = tuple(
            action.strip()
            for action in recommended_actions
            if action and action.strip()
        )
        for previous, current in zip(
            normalized_root_causes, normalized_root_causes[1:], strict=False
        ):
            if previous.confidence() < current.confidence():
                raise ValueError("候选根因必须按置信度降序排列")

        return cls(
            _anomalies=normalized_anomalies,
            _hypotheses=normalized_hypotheses,
            _root_causes=normalized_root_causes,
            _recommended_actions=normalized_actions,
            _confidence=float(confidence),
            _unresolved=normalized_unresolved,
        )

    def anomalies(self) -> tuple[Evidence, ...]:
        """已定位异常。"""
        return self._anomalies

    def hypotheses(self) -> tuple[Hypothesis, ...]:
        """全部假设。"""
        return self._hypotheses

    def root_causes(self) -> tuple[CandidateRootCause, ...]:
        """有序候选根因。"""
        return self._root_causes

    def recommended_actions(self) -> tuple[str, ...]:
        """建议动作。"""
        return self._recommended_actions

    def confidence(self) -> float:
        """整体置信度。"""
        return self._confidence

    def unresolved(self) -> tuple[Hypothesis, ...]:
        """未排除假设。"""
        return self._unresolved


def render_brief(conclusion: Conclusion) -> str:
    """把结论渲染为简报；每条结论句末附 evidence_id。"""
    if conclusion is None:
        raise ValueError("结论不能为空")

    lines = [
        "# 诊断简报",
        f"- 整体置信度：{_format_confidence(conclusion.confidence())}",
        "",
        "## 已定位异常",
    ]
    if conclusion.anomalies():
        for evidence in conclusion.anomalies():
            entity = evidence.possibly_affected_entity()
            lines.append(
                f"- {entity.name()} 的 {evidence.signal()}："
                f"{evidence.deviation()}（证据：{evidence.evidence_id()}）"
            )
    else:
        lines.append("- 未定位到异常。")

    lines.extend(["", "## 候选根因"])
    if conclusion.root_causes():
        for index, root_cause in enumerate(conclusion.root_causes(), start=1):
            lines.append(
                f"{index}. {root_cause.statement()}（实体："
                f"{root_cause.entity().name()}，置信度："
                f"{_format_confidence(root_cause.confidence())}；证据："
                f"{'、'.join(root_cause.evidence_ids())}）"
            )
    else:
        checked_ids = _conclusion_evidence_ids(conclusion)
        checked_text = "、".join(checked_ids) if checked_ids else "无"
        lines.append(f"- 证据不足，未形成有证据支持的根因；已检查证据：{checked_text}")

    lines.extend(["", "## 未排除项"])
    if conclusion.unresolved():
        for hypothesis in conclusion.unresolved():
            evidence_ids = hypothesis.supporting_evidence_ids()
            evidence_text = "、".join(evidence_ids) if evidence_ids else "无"
            lines.append(
                f"- {hypothesis.statement()}（状态："
                f"{hypothesis.status().value}；证据：{evidence_text}）"
            )
    else:
        lines.append("- 无未排除假设。")
    return "\n".join(lines)


def _conclusion_evidence_ids(conclusion: Conclusion) -> tuple[str, ...]:
    """收集结论中出现的全部 evidence_id，供证据不足的简报引用。"""
    ids = [evidence.evidence_id() for evidence in conclusion.anomalies()]
    for hypothesis in conclusion.hypotheses():
        ids.extend(hypothesis.supporting_evidence_ids())
    return tuple(dict.fromkeys(ids))


def _format_confidence(value: float) -> str:
    """把 0~1 的置信度格式化为百分比。"""
    return f"{value:.0%}"
