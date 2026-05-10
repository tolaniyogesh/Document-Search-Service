import json
import uuid
from datetime import datetime, timezone

import structlog
from elasticsearch import AsyncElasticsearch, NotFoundError
import redis.asyncio as aioredis
from fastapi import HTTPException

from app.config import Settings
from app.core.elasticsearch import ensure_tenant_index
from app.core.redis_client import cache_invalidate_prefix
from app.models.document import DocumentCreate, DocumentRecord, DocumentResponse

logger = structlog.get_logger(__name__)

_STREAM_KEY_PREFIX = "indexing"


async def index_document(
    tenant_id: str,
    doc: DocumentCreate,
    es: AsyncElasticsearch,
    redis: aioredis.Redis,
    settings: Settings,
) -> DocumentResponse:
    doc_id = str(uuid.uuid4())
    indexed_at = datetime.now(timezone.utc)

    await ensure_tenant_index(tenant_id, es, settings)

    body = {
        "title": doc.title,
        "content": doc.content,
        "metadata": doc.metadata,
        "tenant_id": tenant_id,
        "indexed_at": indexed_at.isoformat(),
    }

    # Publish to Redis Stream for durable async processing by the indexing worker.
    # MAXLEN keeps the stream bounded; approximate trimming (~ operator) is O(1).
    stream_key = f"{_STREAM_KEY_PREFIX}:{tenant_id}"
    await redis.xadd(
        stream_key,
        {"doc_id": doc_id, "payload": json.dumps(body)},
        maxlen=settings.stream_max_len,
        approximate=True,
    )

    # Index synchronously as well so the document is immediately searchable in the demo.
    await es.index(
        index=settings.index_name(tenant_id),
        id=doc_id,
        document=body,
        refresh=settings.es_refresh_policy,
    )

    logger.info("document_indexed", tenant_id=tenant_id, doc_id=doc_id)
    return DocumentResponse(id=doc_id, tenant_id=tenant_id, status="indexed", indexed_at=indexed_at)


async def get_document(
    tenant_id: str,
    doc_id: str,
    es: AsyncElasticsearch,
    settings: Settings,
) -> DocumentRecord:
    try:
        resp = await es.get(index=settings.index_name(tenant_id), id=doc_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Document not found")

    src = resp["_source"]

    # Defence-in-depth: verify stored tenant_id matches the requesting tenant.
    # The index-per-tenant design already enforces isolation, but this adds a
    # second check against any future index aliasing or migration mistakes.
    if src.get("tenant_id") != tenant_id:
        logger.error(
            "tenant_id_mismatch_on_read",
            tenant_id=tenant_id,
            doc_id=doc_id,
            stored_tenant=src.get("tenant_id"),
        )
        raise HTTPException(status_code=404, detail="Document not found")

    return DocumentRecord(
        id=doc_id,
        tenant_id=tenant_id,
        title=src["title"],
        content=src["content"],
        metadata=src.get("metadata", {}),
        indexed_at=src["indexed_at"],
    )


async def delete_document(
    tenant_id: str,
    doc_id: str,
    es: AsyncElasticsearch,
    redis: aioredis.Redis,
    settings: Settings,
) -> dict:
    try:
        resp = await es.get(index=settings.index_name(tenant_id), id=doc_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Document not found")

    if resp["_source"].get("tenant_id") != tenant_id:
        logger.error(
            "tenant_id_mismatch_on_delete",
            tenant_id=tenant_id,
            doc_id=doc_id,
        )
        raise HTTPException(status_code=404, detail="Document not found")

    await es.delete(
        index=settings.index_name(tenant_id),
        id=doc_id,
        refresh=settings.es_refresh_policy,
    )

    deleted_keys = await cache_invalidate_prefix(redis, f"search:{tenant_id}:")
    logger.info("document_deleted", tenant_id=tenant_id, doc_id=doc_id, cache_keys_cleared=deleted_keys)

    return {"id": doc_id, "status": "deleted"}
