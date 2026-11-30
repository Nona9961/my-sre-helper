"""FastAPI 应用入口。"""

import agentscope
from fastapi import FastAPI

app = FastAPI(title="SRE AGENT", version="0.1.0", description="SRE 诊断代理服务")


@app.get("/")
def root() -> dict[str, str]:
    """返回服务基本信息。"""
    return {
        "service": "sre-helper",
        "docs": "/docs",
    }


@app.get("/health")
def health() -> dict[str, str]:
    """返回服务健康状态。"""
    return {
        "status": "ok",
        "agentscope_version": agentscope.__version__,
    }
