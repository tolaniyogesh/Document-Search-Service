import time
from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.config import get_settings

router = APIRouter(tags=["health"])


class DependencyStatus(BaseModel):
    status: str
    response_ms: int


class HealthResponse(BaseModel):
    status: str
    version: str
    dependencies: dict[str, DependencyStatus]


@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request):
    settings = get_settings()
    es = request.app.state.es
    redis = request.app.state.redis

    deps: dict[str, DependencyStatus] = {}
    overall = "healthy"

    # Check Elasticsearch
    t0 = time.monotonic()
    try:
        cluster_health = await es.cluster.health(timeout="3s")
        es_status = cluster_health.get("status", "red")
        deps["elasticsearch"] = DependencyStatus(
            status=es_status,
            response_ms=int((time.monotonic() - t0) * 1000),
        )
        if es_status == "red":
            overall = "unhealthy"
        elif es_status == "yellow" and overall == "healthy":
            overall = "degraded"
    except Exception:
        deps["elasticsearch"] = DependencyStatus(status="unreachable", response_ms=int((time.monotonic() - t0) * 1000))
        overall = "unhealthy"

    # Check Redis
    t0 = time.monotonic()
    try:
        await redis.ping()
        deps["redis"] = DependencyStatus(status="connected", response_ms=int((time.monotonic() - t0) * 1000))
    except Exception:
        deps["redis"] = DependencyStatus(status="disconnected", response_ms=int((time.monotonic() - t0) * 1000))
        overall = "unhealthy"

    return HealthResponse(status=overall, version=settings.app_version, dependencies=deps)
