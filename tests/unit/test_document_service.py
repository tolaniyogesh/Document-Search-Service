import os
import pytest
from unittest.mock import AsyncMock
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "test-secret-value-that-is-at-least-32-characters-long")

from app.models.document import DocumentCreate
from app.services import document_service


@pytest.mark.asyncio
async def test_index_document_returns_response(mock_es, mock_redis, settings):
    mock_es.index = AsyncMock()
    mock_es.indices.exists = AsyncMock(return_value=True)
    mock_redis.xadd = AsyncMock()

    doc = DocumentCreate(title="Test Doc", content="Hello world")
    result = await document_service.index_document("acme-corp", doc, mock_es, mock_redis, settings)

    assert result.tenant_id == "acme-corp"
    assert result.status == "indexed"
    assert result.id is not None
    mock_es.index.assert_called_once()


@pytest.mark.asyncio
async def test_get_document_not_found_raises_404(mock_es, settings):
    from elasticsearch import NotFoundError
    mock_es.get = AsyncMock(side_effect=NotFoundError(404, {}, {}))

    with pytest.raises(HTTPException) as exc_info:
        await document_service.get_document("acme-corp", "00000000-0000-4000-a000-000000000001", mock_es, settings)

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_get_document_tenant_mismatch_raises_404(mock_es, settings):
    mock_es.get = AsyncMock(return_value={
        "_source": {
            "title": "Doc",
            "content": "Content",
            "metadata": {},
            "indexed_at": "2026-05-04T10:00:00Z",
            "tenant_id": "other-tenant",
        }
    })

    with pytest.raises(HTTPException) as exc_info:
        await document_service.get_document("acme-corp", "00000000-0000-4000-a000-000000000001", mock_es, settings)

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_delete_invalidates_cache(mock_es, mock_redis, settings):
    mock_es.get = AsyncMock(return_value={
        "_source": {
            "tenant_id": "acme-corp",
            "title": "T",
            "content": "C",
            "metadata": {},
            "indexed_at": "2026-01-01",
        }
    })
    mock_es.delete = AsyncMock()
    mock_redis.scan = AsyncMock(return_value=(0, ["search:acme-corp:abc123"]))
    mock_redis.delete = AsyncMock(return_value=1)

    result = await document_service.delete_document("acme-corp", "00000000-0000-4000-a000-000000000001", mock_es, mock_redis, settings)

    assert result["status"] == "deleted"
    mock_es.delete.assert_called_once()
