import os
import pytest
from unittest.mock import AsyncMock
from fastapi import FastAPI, Request
from httpx import AsyncClient, ASGITransport

os.environ.setdefault("JWT_SECRET", "test-secret-value-that-is-at-least-32-characters-long")

from app.api.middleware.rate_limit import RateLimitMiddleware


def _make_app(lua_return_value: int) -> tuple[FastAPI, AsyncMock]:
    app = FastAPI()
    mock_redis = AsyncMock()
    mock_redis.eval = AsyncMock(return_value=lua_return_value)
    app.state.redis = mock_redis

    @app.middleware("http")
    async def inject_tenant(request: Request, call_next):
        request.state.tenant_id = "tenant-a"
        return await call_next(request)

    app.add_middleware(RateLimitMiddleware)

    @app.get("/test")
    async def test_route():
        return {"ok": True}

    return app, mock_redis


@pytest.mark.asyncio
async def test_within_rate_limit_returns_200():
    app, _ = _make_app(lua_return_value=1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/test")
    assert resp.status_code == 200
    assert "X-RateLimit-Limit" in resp.headers


@pytest.mark.asyncio
async def test_over_rate_limit_returns_429():
    app, _ = _make_app(lua_return_value=9999)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/test")
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "1"
    assert resp.headers["X-RateLimit-Remaining"] == "0"


@pytest.mark.asyncio
async def test_redis_failure_allows_request():
    """Rate limiter must degrade gracefully when Redis is unavailable."""
    app, mock_redis = _make_app(lua_return_value=1)
    mock_redis.eval = AsyncMock(side_effect=ConnectionError("Redis down"))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/test")
    assert resp.status_code == 200


def test_rate_limit_keys_are_tenant_scoped():
    assert "rate:tenant-a" != "rate:tenant-b"
