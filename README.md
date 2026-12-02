# sre_helper

`sre_helper` 是一个简单的 **SRE Agent Core**：接收症状，按“AI 判断异常 → 生成可证伪假设 → 逐条独立验证 → 全局结论合成 → 结案”输出诊断结果。Core 默认只读。

本文面向集成者。按顺序完成：运行 Core → 选择适配器 → 接入自己的数据源 → 验证。

## 1. Core 边界

Core 提供：

- 诊断领域模型与聚合根：症状、证据、假设、结论；
- 调查编排、预算控制、假设生命周期与全局结论合成；
- HTTP 入口，以及 RCAEval 离线评测入口；
- 结构化结论与简报。

Core 只提供内核能力；生产采集器、持久化、测试体系与部署安全由使用方扩展，安全与持久化边界见 1.1。

### 1.1 安全与持久化边界

Core 只负责诊断主流程。以下能力由部署方承担：

- **HTTP 鉴权**：`/investigations` 与 `/events` 默认无认证、无授权；部署时须置于可信网关或反向代理之后，由外层完成认证、访问控制与限流。
- **SSRF 防护**：`/events` 的 `endpoint`、`target`、`url` 字段会触发服务端对给定 URL 的一次 GET 探测（`diagnosis/infra/endpoint_probe.py`）；Core 不校验目标地址、不限制 scheme，也不阻断内网、回环或云元数据地址。`/events` 只应对可信事件源开放，并在网络层限制可探测地址范围。
- **持久化**：`context_id` 由进程内 `itertools.count(1)` 生成；调查上下文和结论只存在于当前进程与单次调查生命周期。重启、多 worker 或水平扩容会重置/分散 ID，且不会保留历史调查记录。需要审计、回放或跨进程查询时，由调用方保存 `/investigations`、`/events` 的响应，或在集成层实现持久化适配器。

部署前检查：

- 服务是否只监听可信网络，或已在网关/反向代理后启用认证与访问控制；
- `/events` 是否只接受可信事件源，且网络策略限制 `endpoint` 可访问的地址范围；
- 是否已决定由调用方保存调查结果，不依赖 Core 保存历史。

## 2. 快速启动

完成标准：服务能启动，`/docs` 可访问。

```powershell
cd sre_helper
uv sync
Copy-Item .env.example .env
```

在 `.env` 中填写：

```text
DEEPSEEK_API_KEY=...
DEEPSEEK_BASE_URL=...
DEEPSEEK_MODEL=...
```

启动：

```powershell
uv run uvicorn sre_helper.main:app --reload --port 8000
```

预算在 `config.toml` 的 `[investigation]` 段配置，当前为工具 ≤45 次、时长 ≤300 秒、token ≤500000。可用 `SRE_MAX_TOOL_CALLS`、`SRE_MAX_DURATION_SECONDS`、`SRE_MAX_TOKENS` 覆盖，或用 `SRE_CONFIG_PATH` 指向其他配置文件。

## 3. 选择适配器

Core 默认只使用 DeepSeek 和内置提示词；默认 HTTP 入口不注入生产采集工具。接入自己的系统时，按需求实现一个或多个适配器：

| 需求 | 适配器 | 参考实现 |
|---|---|---|
| 指标数据进入调查 | `ingest_snapshot()` / `ingest_offline_file()` / `ingest_push()` | `collectors/metrics/metric_entry.py` |
| AI 按需查询指标、日志、trace | `ToolkitSession` | `evaluation/rcaeval/rcaeval_tools.py` |
| 低信息量事件探测 | `LowInformationProbe` | `diagnosis/infra/endpoint_probe.py` |
| 替换分析、验证或结论合成策略 | `DiagnosisAgent` / `HypothesisVerifier` / `ConclusionSynthesizer` | `diagnosis/infra/agentscope_*.py` |

适配器放在 `collectors/` 或独立集成包中；只依赖 `diagnosis/application` 的端口与 `diagnosis/domain` 的契约，不反向依赖 `diagnosis/api`。

### 3.1 工具会话适配器：`ToolkitSession`

当 AI 需要在调查中按需查询你的数据源时，实现 `sre_helper.diagnosis.infra.toolkit_session.ToolkitSession`：

```python
from agentscope.tool import Toolkit

from sre_helper.diagnosis.domain.evidence import Evidence
from sre_helper.diagnosis.infra.toolkit_session import ToolkitSession


class MyToolkitSession(ToolkitSession):
    """一次调查使用的只读工具会话。"""

    def __init__(self, source) -> None:
        self._source = source
        self._evidence: list[Evidence] = []
        self._tool_calls = 0
        self._toolkit = Toolkit(tools=[...])  # 你的只读工具

    def toolkit(self) -> Toolkit:
        return self._toolkit

    def evidence(self) -> tuple[Evidence, ...]:
        return tuple(self._evidence)

    def tool_call_count(self) -> int:
        return self._tool_calls
```

完成标准：

- 工具只读；
- 每次查询生成一条带稳定 `evidence_id` 与 `raw_ref` 的 `Evidence`，并加入 `evidence()`；
- 工具参数使用实体、服务、时间窗等语义字段；
- 每次工具调用累加 `tool_call_count`，供否证查询预算统计。

`ToolkitSession` 是结构协议，不要求继承；实现三个方法即可。完整参考见 `evaluation/rcaeval/rcaeval_tools.py` 的 `RCAEvalAgentToolkit`；它只适用于 RCAEval case，生产接入时按同一接口重写。

### 3.2 症状与证据适配器

已有指标数据时，构造 `MetricSnapshot` 后调用 `ingest_snapshot()`；离线文件用 `ingest_offline_file()`，推送文本用 `ingest_push()`，入口在 `sre_helper.collectors.metrics.metric_entry`。

其他数据源直接构造 `Symptom` 与 `Evidence`：

- `Evidence.evidence_id` 必须稳定、可回查；
- `Evidence.raw_ref` 指向原始数据位置；
- `Evidence.deviation` 描述相对基线的偏离；
- 一条症状可携带多条 `Evidence`。

参考 `collectors/metrics/metric_adapter.py` 的构造方式。

### 3.3 低信息量探测：`LowInformationProbe`

事件入口缺少实体或时间窗时，Core 调用一次探测。实现 `sre_helper.diagnosis.application.ports.LowInformationProbe`：

```python
from sre_helper.diagnosis.application.ports import LowInformationProbe
from sre_helper.diagnosis.domain.evidence import Evidence


class MyProbe(LowInformationProbe):
    async def probe(self, target: str | None) -> Evidence | None:
        # 做一次端点存活或最近变更查询，返回结构化 Evidence；无目标返回 None
        ...
```

在组合根 `main.py` 中替换 `app.state.endpoint_probe`。

### 3.4 AI 端口适配器

默认实现使用 AgentScope + DeepSeek。需要替换模型或分析策略时，实现以下 application 端口：

- `DiagnosisAgent.analyze(AnalysisRequest) -> AnalysisResult`
- `HypothesisVerifier.verify(HypothesisVerificationRequest) -> HypothesisVerificationResult`
- `ConclusionSynthesizer.synthesize(ConclusionSynthesisRequest) -> ConclusionSynthesisResult`

这些端口只接收结构化契约，不依赖 FastAPI、AgentScope 或具体数据源。

## 4. 装配

在组合根注入工具会话和探测适配器：

```python
from sre_helper.diagnosis.infra.investigation_factory import (
    create_investigation_orchestration_service,
)
from my_adapters import MyToolkitSession

service = create_investigation_orchestration_service(
    analysis_session_factory=lambda: MyToolkitSession(source),
    verification_session_factory=lambda: MyToolkitSession(source),
)
```

HTTP 入口的默认装配在 `main.py` 的 `_create_investigation_service()`；生产接入时替换它，并把 `app.state.endpoint_probe` 换成自己的探测实现。

## 5. 验证

完成标准：

- `uv run ruff check src` 通过；
- `uv run ruff format --check src` 通过；
- `uv run python -m compileall -q src` 通过；
- `uv run pyright src` 通过；
- `uv run python -m sre_helper.evaluation.rcaeval_runner --data-root datas --limit 3 --dry-run` 能发现 case。

RCAEval 实际运行示例：

```powershell
uv run python -m sre_helper.evaluation.rcaeval_runner --data-root datas --case RE3 --limit 3
```

## 6. 目录

- `src/sre_helper/diagnosis/domain/`：诊断领域对象、聚合根与值对象；
- `src/sre_helper/diagnosis/application/`：入口用例、分析、假设验证、全局结论合成与调查编排；
- `src/sre_helper/diagnosis/infra/`：AgentScope / DeepSeek 实现、工具会话协议与工厂；
- `src/sre_helper/diagnosis/api/`：HTTP 路由与请求/响应转换；
- `src/sre_helper/collectors/`：指标采集适配器示例；
- `src/sre_helper/evaluation/`：RCAEval 评测适配器与 runner；
- `src/sre_helper/shared/`：跨域共享内核。