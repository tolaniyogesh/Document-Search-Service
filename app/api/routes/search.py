from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from elasticsearch import AsyncElasticsearch
import redis.asyncio as aioredis

from app.config import get_settings
from app.core.circuit_breaker import CircuitBreaker
from app.dependencies import get_es, get_redis, get_tenant_id
from app.models.search import SearchResponse
from app.services import search_service

router = APIRouter(tags=["search"])

_es_breaker = CircuitBreaker(name="elasticsearch-search", failure_threshold=5, recovery_timeout=30.0)


@router.get("/search", response_model=SearchResponse)
async def search(
    q: str = Query(..., min_length=1, max_length=512, description="Search query string"),
    page: int = Query(1, ge=1, le=1000, description="Page number"),
    size: int = Query(10, ge=1, le=100, description="Results per page"),
    tags: Optional[str] = Query(None, max_length=512, description="Comma-separated tag filters (max 20 tags)"),
    author: Optional[str] = Query(None, min_length=1, max_length=256, description="Filter by author"),
    tenant_id: str = Depends(get_tenant_id),
    es: AsyncElasticsearch = Depends(get_es),
    redis: aioredis.Redis = Depends(get_redis),
):
    settings = get_settings()

    if tags is not None:
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        if len(tag_list) > settings.max_tags_per_query:
            raise HTTPException(
                status_code=400,
                detail=f"Too many tag filters. Maximum allowed: {settings.max_tags_per_query}",
            )

    return await _es_breaker.call(
        search_service.search_documents,
        tenant_id, q, page, size, tags, author, es, redis, settings,
    )
