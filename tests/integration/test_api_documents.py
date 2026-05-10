import os
import pytest
from unittest.mock import AsyncMock
from httpx import AsyncClient, ASGITransport

os.environ.setdefault("JWT_SECRET", "test-secret-value-that-is-at-least-32-characters-long")
os.environ.setdefault("ENVIRONMENT", "development")

from app.main import app

TENANT = "test-tenant"
AUTH_HEADERS = {"X-Tenant-ID": TENANT}


@pytest.fixture(autouse=True)
def patch_clients(mock_es, mock_redis):
    app.state.es = mock_es
    app.state.redis = mock_redis


@pytest.mark.asyncio
async def test_index_document(mock_es, mock_redis):
    mock_es.index = AsyncMock()
    mock_es.indices.exists = AsyncMock(return_value=True)
    mock_redis.xadd = AsyncMock()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/documents",
            json={"title": "Integration Test", "content": "This is a test document."},
            headers=AUTH_HEADERS,
        )

    assert resp.status_code == 202
    body = resp.json()
    assert body["tenant_id"] == TENANT
    assert body["status"] == "indexed"
    assert "id" in body


@pytest.mark.asyncio
async def test_get_document(mock_es):
    doc_id = "00000000-0000-4000-a000-000000000001"
    mock_es.get = AsyncMock(return_value={
        "_source": {
            "title": "Test",
            "content": "Body",
            "metadata": {},
            "indexed_at": "2026-05-04T10:00:00Z",
            "tenant_id": TENANT,
        }
    })

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(f"/documents/{doc_id}", headers=AUTH_HEADERS)

    assert resp.status_code == 200
    assert resp.json()["id"] == doc_id


@pytest.mark.asyncio
async def test_get_document_invalid_uuid_returns_400(mock_es):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/documents/../etc/passwd", headers=AUTH_HEADERS)
    assert resp.status_code in (400, 404)


@pytest.mark.asyncio
async def test_get_document_not_found(mock_es):
    from elasticsearch import NotFoundError
    mock_es.get = AsyncMock(side_effect=NotFoundError(404, {}, {}))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/documents/00000000-0000-4000-a000-000000000001", headers=AUTH_HEADERS)

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_delete_document(mock_es, mock_redis):
    doc_id = "00000000-0000-4000-a000-000000000002"
    mock_es.get = AsyncMock(return_value={
        "_source": {
            "tenant_id": TENANT,
            "title": "T",
            "content": "C",
            "metadata": {},
            "indexed_at": "2026-01-01",
        }
    })
    mock_es.delete = AsyncMock()
    mock_redis.scan = AsyncMock(return_value=(0, []))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.delete(f"/documents/{doc_id}", headers=AUTH_HEADERS)

    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"


@pytest.mark.asyncio
async def test_health_endpoint(mock_es, mock_redis):
    mock_es.cluster.health = AsyncMock(return_value={"status": "green"})
    mock_redis.ping = AsyncMock(return_value=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "healthy"
    assert "elasticsearch" in body["dependencies"]
    assert "redis" in body["dependencies"]


@pytest.mark.asyncio
async def test_security_headers_present(mock_es, mock_redis):
    mock_es.cluster.health = AsyncMock(return_value={"status": "green"})
    mock_redis.ping = AsyncMock(return_value=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/health")

    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert "X-Request-ID" in resp.headers


@pytest.mark.asyncio
async def test_no_auth_returns_401():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/documents/00000000-0000-4000-a000-000000000001")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_content_too_large_returns_422():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/documents",
            json={"title": "X", "content": "A" * 1_100_000},
            headers=AUTH_HEADERS,
        )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_tenant_isolation(mock_es):
    """A document indexed for tenant-b must not be retrievable as tenant-a."""
    doc_id = "00000000-0000-4000-a000-000000000003"
    mock_es.get = AsyncMock(return_value={
        "_source": {
            "title": "Secret",
            "content": "Confidential",
            "metadata": {},
            "indexed_at": "2026-05-04T10:00:00Z",
            "tenant_id": "tenant-b",
        }
    })

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(f"/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-a"})

    assert resp.status_code == 404
