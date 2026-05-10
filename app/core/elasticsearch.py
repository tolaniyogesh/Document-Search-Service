import structlog
from elasticsearch import AsyncElasticsearch, BadRequestError
from app.config import Settings
from app.core.security import is_valid_tenant_id

logger = structlog.get_logger(__name__)

_INDEX_SETTINGS = {
    "number_of_shards": 2,
    "number_of_replicas": 1,
    "refresh_interval": "1s",
    "analysis": {
        "analyzer": {
            "content_analyzer": {
                "type": "english",
                "stopwords": "_english_",
            }
        }
    },
}

_INDEX_MAPPINGS = {
    "properties": {
        "title": {"type": "text", "fields": {"keyword": {"type": "keyword", "ignore_above": 512}}},
        "content": {"type": "text", "analyzer": "content_analyzer"},
        "tenant_id": {"type": "keyword"},
        "indexed_at": {"type": "date"},
        "metadata": {
            "type": "object",
            "dynamic": True,
            "properties": {
                "author": {"type": "keyword"},
                "tags": {"type": "keyword"},
                "created_at": {"type": "date", "ignore_malformed": True},
            },
        },
    }
}


def create_es_client(settings: Settings) -> AsyncElasticsearch:
    return AsyncElasticsearch(
        hosts=[settings.elasticsearch_url],
        retry_on_timeout=True,
        max_retries=3,
        request_timeout=10,
    )


async def ensure_tenant_index(tenant_id: str, es: AsyncElasticsearch, settings: Settings) -> None:
    if not is_valid_tenant_id(tenant_id):
        raise ValueError(f"Invalid tenant ID format: {tenant_id!r}")

    index_name = settings.index_name(tenant_id)

    exists = await es.indices.exists(index=index_name)
    if exists:
        return

    try:
        # Use keyword arguments — body= is deprecated in ES 8.x
        await es.indices.create(
            index=index_name,
            settings=_INDEX_SETTINGS,
            mappings=_INDEX_MAPPINGS,
        )
        logger.info("created_tenant_index", tenant_id=tenant_id, index=index_name)
    except BadRequestError as exc:
        # resource_already_exists_exception: another concurrent request created it first — safe to ignore
        if "resource_already_exists_exception" in str(exc).lower():
            logger.debug("tenant_index_already_exists", tenant_id=tenant_id, index=index_name)
        else:
            raise
