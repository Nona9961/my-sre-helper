"""FastAPI 应用入口。"""

import logging

from fastapi import FastAPI

from sre_helper.diagnosis.api.http_routes import router as diagnosis_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

app = FastAPI(title="SRE AGENT", version="0.1.0", description="SRE 诊断代理服务")
app.include_router(diagnosis_router)
