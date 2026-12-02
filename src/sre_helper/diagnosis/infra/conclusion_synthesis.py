"""基于 AgentScope 的全局结论合成器。"""

import logging
import time

from agentscope.agent import Agent
from agentscope.message import UserMsg
from agentscope.model import DeepSeekChatModel

from sre_helper.diagnosis.application.conclusion_contracts import (
    ConclusionSynthesisRequest,
    ConclusionSynthesisResult,
)
from sre_helper.diagnosis.domain.conclusion import RootCauseRank, RootCauseRanking
from sre_helper.diagnosis.infra.conclusion_synthesis_schemas import (
    ConclusionSynthesisSchema,
)
from sre_helper.diagnosis.infra.prompts import (
    CONCLUSION_SYNTHESIS_SYSTEM_PROMPT,
    build_conclusion_synthesis_prompt,
)

logger = logging.getLogger(__name__)


class AgentScopeConclusionSynthesizer:
    """用单次独立模型会话完成全局结论合成。"""

    def __init__(
        self,
        model: DeepSeekChatModel,
        system_prompt: str | None = None,
    ) -> None:
        """初始化合成器；不注入任何工具。"""
        if model is None:
            raise ValueError("DeepSeek 模型不能为空")
        self._model = model
        self._system_prompt = system_prompt or CONCLUSION_SYNTHESIS_SYSTEM_PROMPT

    async def synthesize(
        self, request: ConclusionSynthesisRequest
    ) -> ConclusionSynthesisResult:
        """综合全部假设的验证结果，返回主根因与候选排序。"""
        if request is None:
            raise ValueError("结论合成请求不能为空")
        agent = Agent(
            name="conclusion-synthesis",
            system_prompt=self._system_prompt,
            model=self._model,
        )
        message = UserMsg(
            name="diagnosis-orchestrator",
            content=build_conclusion_synthesis_prompt(request),
        )
        logger.info(
            "全局结论合成开始：hypotheses=%d",
            len(request.hypotheses),
        )
        started_at = time.monotonic()
        reply = await agent.reply(
            inputs=message,
            structured_schema=ConclusionSynthesisSchema,
        )
        logger.info(
            "全局结论合成结束：耗时=%.2fs，finished_reason=%s",
            time.monotonic() - started_at,
            reply.finished_reason,
        )
        if request.budget is not None:
            request.budget.record_tokens(_usage_tokens(reply.usage))
        if reply.structured_output is None:
            raise RuntimeError(
                f"结论合成未返回结构化输出，finished_reason={reply.finished_reason}"
            )
        schema = ConclusionSynthesisSchema.model_validate(reply.structured_output)
        ranking = RootCauseRanking.create(
            primary_hypothesis_id=schema.primary_hypothesis_id,
            ranks=tuple(
                RootCauseRank.create(
                    hypothesis_id=item.hypothesis_id,
                    confidence=item.confidence,
                    rationale=item.rationale,
                )
                for item in schema.ranked_hypotheses
            ),
            overall_confidence=schema.overall_confidence,
        )
        return ConclusionSynthesisResult(
            ranking=ranking,
            summary=schema.summary,
            recommended_actions=tuple(schema.recommended_actions),
        )


def _usage_tokens(usage: object | None) -> int:
    """返回一次模型调用的输入与输出 token 总数。"""
    if usage is None:
        return 0
    return int(getattr(usage, "input_tokens", 0) or 0) + int(
        getattr(usage, "output_tokens", 0) or 0
    )
