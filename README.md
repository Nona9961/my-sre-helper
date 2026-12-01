# sre_helper

SRE 调查代理的 Python 实现：从症状出发，按“AI 判断异常 → 生成可证伪假设 → 逐条独立验证 → 结案”的链路输出诊断结果。默认只读。

## 当前能力

- 指标入口：离线指标文件 / RCAEval case 目录 / 推送指标 → `Symptom` + `Evidence`；
- HTTP 入口：`POST /investigations` 接收自然语言症状，`POST /events` 接收 push 事件；两者都异步执行调查编排并返回结构化结论与简报；缺锚点时返回反问或记低信息量症状并探测一次；
- AI 分析：DeepSeek 判断异常，生成最多 4 条可证伪假设；
- 假设补采：验证会话通过 AgentScope 工具按需查询 metric / log / trace，工具 Evidence 写入假设台账并计入否证查询预算（生产数据源适配器待接入）；验证会话首条工具调用强制匹配最快否证查询；
- 初始拓面：不做独立采集编排，由 AI 在分析会话中按需调用只读工具完成；
- 假设验证：每条假设使用独立 AgentScope 会话，输出 `supported` / `rejected` / `inconclusive`；
- 调查编排：`created → collecting → analyzing → concluded`；调查级预算为总工具调用 ≤35、总时长 ≤240 秒，预算耗尽后在下一轮推理禁止调用工具并保留最终结构化输出，标记 `budget_exhausted`；同一轮已生成的批量工具调用可能使实际执行数超出上限 1 个批次；
- 结论与简报：结案后由 `DiagContext` 派生候选根因、未排除项与整体置信度，`render_brief()` 输出每条结论带 `evidence_id` 的简报；
- 上下文体积：分析阶段记录 AgentScope 返回的输入 token 数与原始数据文件字节数之比（token/byte），并随调查结果返回。

当前未接入：生产日志/链路数据源适配器、持久化。

## 运行

```powershell
cd sre_helper
uv sync
```

复制 `.env.example` 为 `.env`，再填写以下必填项（只写名称，不写值）：

```powershell
Copy-Item .env.example .env
```

```text
DEEPSEEK_API_KEY=...
DEEPSEEK_BASE_URL=...
DEEPSEEK_MODEL=...
```

调查预算初值在 `config.toml` 的 `[investigation]` 段；支持 `SRE_CONFIG_PATH` 指定其他配置文件，或 `SRE_MAX_TOOL_CALLS` / `SRE_MAX_DURATION_SECONDS` / `SRE_MAX_TOKENS` 环境变量覆盖。

## 使用示例

```python
import asyncio
from pathlib import Path

from sre_helper.collectors.metrics.metric_entry import ingest_offline_file
from sre_helper.diagnosis.domain.conclusion import render_brief
from sre_helper.diagnosis.infra.investigation_factory import (
    create_investigation_orchestration_service,
)


async def main() -> None:
    symptom = ingest_offline_file(
        path=Path("datas/RE1-SS/carts_cpu/1"),
        affected_object_name="carts",
        report_content="carts 服务 CPU 使用率异常",
    )
    service = create_investigation_orchestration_service()
    result = await service.investigate(context_id=1, symptom=symptom)
    print(result.context.status().value)
    print(render_brief(result.conclusion))


asyncio.run(main())
```

## 检查

```bash
uv run ruff check src
uv run ruff format --check src
uv run python -m compileall -q src
pyright src
```

类型检查使用项目根目录的 `pyrightconfig.json`，它指向本地 `.venv`。以上四项检查（含 `pyright src`）是完成改动前必须执行的门槛，不能只跑 ruff 和 compileall。

## 目录

- `src/sre_helper/diagnosis/domain/`：诊断领域对象与状态；
- `src/sre_helper/diagnosis/application/`：入口用例、分析、假设验证与调查编排；
- `src/sre_helper/diagnosis/infra/`：AgentScope / DeepSeek 实现与工厂；
- `src/sre_helper/diagnosis/api/`：HTTP 路由与请求/响应转换；
- `src/sre_helper/collectors/`：采集接入适配器（指标 CSV/JSON）；
- `src/sre_helper/evaluation/`：RCAEval 评测适配器与 runner；
- `src/sre_helper/shared/`：跨域共享内核；
- `datas/`：离线评测数据。