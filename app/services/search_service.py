import hashlib
import json
from typing import Optional

import structlog
from elasticsearch import AsyncElasticsearch
import redis.asyncio as aioredis

from app.config import Settings
from app.core.redis_client import cache_get, cache_set
from app.core.security import sanitize_log_value
from app.models.search import SearchHit, SearchResponse

logger = structlog.get_logger(__name__)


def _cache_key(tenant_id: str, q: str, page: int, size: int, tags: Optional[str], author: Optional[str]) -> str:
    fingerprint = f"{q}|{page}|{size}|{tags or ''}|{author or ''}"
    digest = hashlib.sha256(fingerprint.encode()).hexdigest()[:16]
    return f"search:{tenant_id}:{digest}"


def _build_query(
    q: str,
    page: int,
    size: int,
    tags: Optional[str],
    author: Optional[str],
    max_tags: int,
) -> dict:
    filters = []
    if tags:
        tag_list = [t.strip() for t in tags.split(",") if t.strip()][:max_tags]
        if tag_list:
            filters.append({"terms": {"metadata.tags": tag_list}})
    if author:
        filters.append({"term": {"metadata.author": author.strip()}})

    query: dict = {
        "bool": {
            "must": [
                {
                    "multi_match": {
                        "query": q,
                        "fields": ["title^3", "content"],
                        "fuzziness": "AUTO",
                        "type": "best_fields",
                    }
                }
            ]
        }
    }
    if filters:
        query["bool"]["filter"] = filters

    return {
        "query": query,
        "highlight": {
            "pre_tags": ["<em>"],
            "post_tags": ["</em>"],
            "fields": {
                "title": {},
                "content": {"fragment_size": 150, "number_of_fragments": 3},
            },
        },
        "aggs": {
            "tags": {"terms": {"field": "metadata.tags", "size": 20}},
            "authors": {"terms": {"field": "metadata.author", "size": 20}},
        },
        "from_": (page - 1) * size,
        "size": size,
    }


async def search_documents(
    tenant_id: str,
    q: str,
    page: int,
    size: int,
    tags: Optional[str],
    author: Optional[str],
    es: AsyncElasticsearch,
    redis: aioredis.Redis,
    settings: Settings,
) -> SearchResponse:
    cache_key = _cache_key(tenant_id, q, page, size, tags, author)

    cached = await cache_get(redis, cache_key)
    if cached is not None:
        logger.info("cache_hit", tenant_id=tenant_id, query_len=len(q))
        result = SearchResponse(**cached)
        result.cache_hit = True
        return result

    es_body = _build_query(q, page, size, tags, author, settings.max_tags_per_query)

    # Use keyword arguments (not body=) to avoid deprecation warning in ES 8.x
    resp = await es.search(
        index=settings.index_name(tenant_id),
        query=es_body["query"],
        highlight=es_body["highlight"],
        aggs=es_body["aggs"],
        from_=es_body["from_"],
        size=es_body["size"],
    )

    hits = []
    for hit in resp["hits"]["hits"]:
        src = hit["_source"]
        hits.append(
            SearchHit(
                id=hit["_id"],
                score=hit["_score"] or 0.0,
                title=src.get("title", ""),
                highlight=hit.get("highlight", {}),
                metadata=src.get("metadata", {}),
            )
        )

    facets: dict = {}
    if "aggregations" in resp:
        aggs = resp["aggregations"]
        if "tags" in aggs:
            facets["tags"] = [{"key": b["key"], "count": b["doc_count"]} for b in aggs["tags"]["buckets"]]
        if "authors" in aggs:
            facets["authors"] = [{"key": b["key"], "count": b["doc_count"]} for b in aggs["authors"]["buckets"]]

    result = SearchResponse(
        query=q,
        total=resp["hits"]["total"]["value"],
        page=page,
        size=size,
        took_ms=resp["took"],
        hits=hits,
        facets=facets,
    )

    await cache_set(redis, cache_key, result.model_dump(mode="json"), settings.cache_ttl_seconds)

    # Sanitize query in logs — may contain PII (names, IDs)
    logger.info(
        "search_executed",
        tenant_id=tenant_id,
        query=sanitize_log_value(q, max_length=80),
        total=result.total,
        took_ms=result.took_ms,
    )
    return result
