import json
import os
import pytest
from unittest.mock import AsyncMock

os.environ.setdefault("JWT_SECRET", "test-secret-value-that-is-at-least-32-characters-long")

from app.services.search_service import search_documents, _build_query, _cache_key
from app.models.search import SearchResponse


def test_cache_key_is_tenant_scoped():
    k1 = _cache_key("tenant-a", "hello", 1, 10, None, None)
    k2 = _cache_key("tenant-b", "hello", 1, 10, None, None)
    assert k1 != k2, "Different tenants must produce different cache keys"


def test_cache_key_is_deterministic():
    k1 = _cache_key("t1", "foo", 1, 10, "tag1", "alice")
    k2 = _cache_key("t1", "foo", 1, 10, "tag1", "alice")
    assert k1 == k2


def test_build_query_fuzzy_enabled():
    query = _build_query("search term", 1, 10, None, None, max_tags=20)
    multi_match = query["query"]["bool"]["must"][0]["multi_match"]
    assert multi_match["fuzziness"] == "AUTO"
    assert "title^3" in multi_match["fields"]
    assert "content" in multi_match["fields"]


def test_build_query_highlight_present():
    query = _build_query("foo", 1, 10, None, None, max_tags=20)
    assert "highlight" in query
    assert "title" in query["highlight"]["fields"]
    assert "content" in query["highlight"]["fields"]


def test_build_query_aggregations_present():
    query = _build_query("foo", 1, 10, None, None, max_tags=20)
    assert "aggs" in query
    assert "tags" in query["aggs"]
    assert "authors" in query["aggs"]


def test_build_query_tag_filter():
    query = _build_query("foo", 1, 10, "finance,legal", None, max_tags=20)
    filters = query["query"]["bool"].get("filter", [])
    assert len(filters) == 1
    assert "terms" in filters[0]
    assert filters[0]["terms"]["metadata.tags"] == ["finance", "legal"]


def test_build_query_tag_filter_capped():
    many_tags = ",".join([f"tag{i}" for i in range(50)])
    query = _build_query("foo", 1, 10, many_tags, None, max_tags=20)
    filters = query["query"]["bool"].get("filter", [])
    assert len(filters[0]["terms"]["metadata.tags"]) == 20


def test_build_query_pagination():
    query = _build_query("foo", 3, 20, None, None, max_tags=20)
    assert query["from_"] == 40
    assert query["size"] == 20


def test_build_query_uses_keyword_params_not_body():
    """Ensures _build_query returns from_ / size keys, not a top-level body dict."""
    query = _build_query("foo", 1, 10, None, None, max_tags=20)
    assert "from_" in query
    assert "size" in query


@pytest.mark.asyncio
async def test_search_cache_hit_skips_es(mock_es, mock_redis, settings):
    cached_data = SearchResponse(
        query="hello", total=1, page=1, size=10, took_ms=5, hits=[], facets={}, cache_hit=False
    ).model_dump(mode="json")
    mock_redis.get = AsyncMock(return_value=json.dumps(cached_data))

    result = await search_documents("tenant-a", "hello", 1, 10, None, None, mock_es, mock_redis, settings)

    assert result.cache_hit is True
    mock_es.search.assert_not_called()


@pytest.mark.asyncio
async def test_search_calls_es_on_miss(mock_es, mock_redis, settings):
    mock_redis.get = AsyncMock(return_value=None)
    mock_es.search = AsyncMock(return_value={
        "took": 10,
        "hits": {"total": {"value": 0}, "hits": []},
        "aggregations": {"tags": {"buckets": []}, "authors": {"buckets": []}},
    })

    result = await search_documents("tenant-a", "hello", 1, 10, None, None, mock_es, mock_redis, settings)

    mock_es.search.assert_called_once()
    assert result.cache_hit is False
    assert result.took_ms == 10
