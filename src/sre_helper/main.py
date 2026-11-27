from fastapi import FastAPI
import agentscope

app = FastAPI(
    title="SRE AGENT",
    version="0.1.0",
    description="test"
)

@app.get("/")
def root() -> dict:
    return {
        "service": "sre-helper",
        "docs": "/docs",
    }


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "agentscope_version": agentscope.__version__,
    }
