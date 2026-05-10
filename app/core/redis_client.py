import json
from typing import Any, Optional

import structlog
import redis.asyncio as aioredis

from app.config import Settings

logger = structlog.get_logger(__name__)

# Cap cached payloads at 1 MB to prevent unbounded Redis memory usage
_MAX_CACHE_VALUE_BYTES = 1 * 1024 * 1024


def create_redis_client(settings: Settings) -> aioredis.Redis:
    return aioredis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_timeout=2.0,
        socket_connect_timeout=2.0,
    )


async def cache_get(redis: aioredis.Redis, key: str) -> Optional[Any]:
    try:
        raw = await redis.get(key)
        if raw is None:
            return None
        return json.loads(raw)
    except Exception:
        logger.warning("cache_get_error", key=key)
        return None


async def cache_set(redis: aioredis.Redis, key: str, value: Any, ttl: int) -> None:
    try:
        serialized = json.dumps(value)
        if len(serialized.encode()) > _MAX_CACHE_VALUE_BYTES:
            logger.warning("cache_value_too_large_skipped", key=key, bytes=len(serialized.encode()))
            return
        await redis.set(key, serialized, ex=ttl)
    except Exception:
        logger.warning("cache_set_error", key=key)


async def cache_invalidate_prefix(redis: aioredis.Redis, prefix: str) -> int:
    """Delete all keys matching prefix* using SCAN to avoid blocking the Redis event loop."""
    cursor = 0
    deleted = 0
    pattern = f"{prefix}*"
    try:
        while True:
            cursor, keys = await redis.scan(cursor=cursor, match=pattern, count=100)
            if keys:
                deleted += await redis.delete(*keys)
            if cursor == 0:
                break
    except Exception:
        logger.warning("cache_invalidate_error", prefix=prefix)
    return deleted
