import logging
from collections.abc import Callable

from agentscope.agent import Agent
from agentscope.message import UserMsg
from agentscope.model import DeepSeekChatModel
from agentscope.tool import Toolkit

from sre_helper.diagnosis.application.verification_contracts import (
    HypothesisVerificationRequest,
    HypothesisVerificationResult,
)
from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.domain.hypothesis import HypothesisStatus
from sre_helper.diagnosis.infra.prompts import (
    HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT,
    TOOL_HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT,
    build_hypothesis_verification_prompt,
    build_tool_hypothesis_verification_prompt,
)
from sre_helper.diagnosis.infra.verification_schemas import (
    HypothesisVerificationSchema,
)

logger = logging.getLogger(__name__)


class AgentScopeHypothesisVerifier:
    """基于 AgentScope 独立会话的假设验证器。"""

    def __init__(
        self,
        model: DeepSeekChatModel,
        system_prompt: str | None = None,
        toolkit: Toolkit | None = None,
        evidence_provider: Callable[[], tuple[Evidence, ...]] | None = None,
        tool_call_counter: Callable[[], int] | None = None,
    ) -> None:
        if model is None:
            raise ValueError("DeepSeek 模型不能为空")
        if system_prompt is None:
            system_prompt = (
                TOOL_HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT
                if toolkit is not None
                else HYPOTHESIS_VERIFICATION_SYSTEM_PROMPT
            )
        if not system_prompt or not system_prompt.strip():
            raise ValueError("系统提示词不能为空")
        self._model = model
        self._system_prompt = system_prompt
        self._toolkit = toolkit
        self._evidence_provider = evidence_provider
        self._tool_call_counter = tool_call_counter

    async def verify(
        self, request: HypothesisVerificationRequest
    ) -> HypothesisVerificationResult:
        """为一条假设创建独立会话并返回结构化验证结果。"""
        if request is None:
            raise ValueError("假设验证请求不能为空")

        # 每次验证都新建 Agent，确保假设之间不共享会话上下文
        agent = Agent(
            name="hypothesis-verification",
            system_prompt=self._system_prompt,
            model=self._model,
            toolkit=self._toolkit,
        )
        message = UserMsg(
            name="diagnosis-orchestrator",
            content=(
                build_tool_hypothesis_verification_prompt(request)
                if self._toolkit is not None
                else build_hypothesis_verification_prompt(request)
            ),
        )
        reply = await agent.reply(
            inputs=message,
            structured_schema=HypothesisVerificationSchema,
        )
        if reply.structured_output is None:
            raise RuntimeError(
                f"AI 未返回假设验证结构化输出，finished_reason={reply.finished_reason}"
            )

        schema = HypothesisVerificationSchema.model_validate(reply.structured_output)
        collected_evidence = (
            self._evidence_provider() if self._evidence_provider is not None else ()
        )
        tool_call_count = (
            self._tool_call_counter() if self._tool_call_counter is not None else 0
        )
        logger.info(
            "AgentScope 假设验证完成：status=%s，evidence=%d，工具调用=%d",
            schema.status,
            len(schema.evidence_ids),
            tool_call_count,
        )
        return HypothesisVerificationResult(
            status=HypothesisStatus(schema.status),
            conclusion=schema.conclusion,
            evidence_ids=tuple(schema.evidence_ids),
            reasoning_summary=schema.reasoning_summary,
            collected_evidence=collected_evidence,
            tool_call_count=tool_call_count,
        )
