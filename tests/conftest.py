import os
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock
from httpx import AsyncClient, ASGITransport

# Must be set before importing app modules so Settings validation passes.
os.environ.setdefault("JWT_SECRET", "test-secret-value-that-is-at-least-32-characters-long")
os.environ.setdefault("ENVIRONMENT", "development")

from app.main import app  # noqa: E402 — import after env setup
from app.config import get_settings


@pytest.fixture
def settings():
    return get_settings()


@pytest.fixture
def mock_es():
    es = AsyncMock()
    es.indices.exists = AsyncMock(return_value=True)
    es.indices.create = AsyncMock()
    es.cluster.health = AsyncMock(return_value={"status": "green"})
    return es


@pytest.fixture
def mock_redis():
    redis = AsyncMock()
    redis.get = AsyncMock(return_value=None)
    redis.set = AsyncMock()
    redis.eval = AsyncMock(return_value=1)      # rate limiter Lua script
    redis.expire = AsyncMock()
    redis.ping = AsyncMock(return_value=True)
    redis.scan = AsyncMock(return_value=(0, []))
    redis.delete = AsyncMock(return_value=0)
    redis.xadd = AsyncMock()
    return redis


@pytest_asyncio.fixture
async def async_client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
