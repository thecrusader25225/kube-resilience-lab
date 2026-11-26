
import os
import socket
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from prometheus_client import (
    Counter,
    Histogram,
    CONTENT_TYPE_LATEST,
    generate_latest,
)

app = FastAPI(
    title="KubeResilience Demo Service",
    description="A workload for Kubernetes resilience experiments.",
    version="0.3.0",
)

STARTED_AT = datetime.now(timezone.utc).isoformat()

POD_NAME = os.getenv("POD_NAME", socket.gethostname())
POD_NAMESPACE = os.getenv("POD_NAMESPACE", "default")
POD_NODE_NAME = os.getenv("POD_NODE_NAME", "unknown")

READINESS_FAILED = False

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "handler", "status_code"],
)

HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "handler"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)


@app.middleware("http")
async def record_http_metrics(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)

    start_time = datetime.now(timezone.utc)

    response = await call_next(request)

    duration = (datetime.now(timezone.utc) - start_time).total_seconds()

    route = request.scope.get("route")
    handler = getattr(route, "path", "unmatched")

    HTTP_REQUESTS.labels(
        method=request.method,
        handler=handler,
        status_code=str(response.status_code),
    ).inc()

    HTTP_REQUEST_DURATION.labels(
        method=request.method,
        handler=handler,
    ).observe(duration)

    return response


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )


def require_local_request(request: Request):
    client_host = request.client.host if request.client else None

    if client_host not in {"127.0.0.1", "::1"}:
        raise HTTPException(
            status_code=403,
            detail="Fault injection is only allowed from localhost.",
        )


@app.get("/")
def index():
    return {
        "service": "kube-resilience-demo",
        "message": "KubeResilience Lab is running",
        "pod": POD_NAME,
        "namespace": POD_NAMESPACE,
        "node": POD_NODE_NAME,
        "started_at": STARTED_AT,
    }


@app.get("/health/live")
def liveness():
    return {
        "status": "alive",
        "pod": POD_NAME,
    }


@app.get("/health/ready")
def readiness():
    if READINESS_FAILED:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not-ready",
                "pod": POD_NAME,
            },
        )

    return {
        "status": "ready",
        "pod": POD_NAME,
    }


@app.post("/__lab/fail-readiness")
def fail_readiness(request: Request):
    require_local_request(request)

    global READINESS_FAILED
    READINESS_FAILED = True

    return {
        "result": "readiness-failure-injected",
        "pod": POD_NAME,
    }


@app.post("/__lab/restore-readiness")
def restore_readiness(request: Request):
    require_local_request(request)

    global READINESS_FAILED
    READINESS_FAILED = False

    return {
        "result": "readiness-restored",
        "pod": POD_NAME,
    }


@app.get("/metadata")
def metadata():
    return {
        "pod": POD_NAME,
        "namespace": POD_NAMESPACE,
        "node": POD_NODE_NAME,
        "hostname": socket.gethostname(),
        "started_at": STARTED_AT,
    }
