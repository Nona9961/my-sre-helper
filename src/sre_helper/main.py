"""FastAPI 应用入口与组合根。"""

import logging
from functools import lru_cache

from fastapi import FastAPI

from sre_helper.diagnosis.api.http_routes import router as diagnosis_router
from sre_helper.diagnosis.application.investigation import (
    InvestigationOrchestrationService,
)
from sre_helper.diagnosis.infra.endpoint_probe import HttpEndpointProbe
from sre_helper.diagnosis.infra.investigation_factory import (
    create_investigation_orchestration_service,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@lru_cache(maxsize=1)
def _create_investigation_service() -> InvestigationOrchestrationService:
    """惰性创建进程级调查服务，避免应用启动时强制读取模型配置。"""
    return create_investigation_orchestration_service()


# Core 不提供 HTTP 鉴权；对外部署时需由外层网关或反向代理完成认证与访问控制。
app = FastAPI(title="SRE AGENT", version="0.1.0", description="SRE 诊断代理服务")
app.include_router(diagnosis_router)
app.state.investigation_service_factory = _create_investigation_service
app.state.endpoint_probe = HttpEndpointProbe()
