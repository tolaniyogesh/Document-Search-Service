"""
Redis Streams consumer for asynchronous document indexing.
Run as: python -m app.core.indexing_worker
"""
import asyncio
import json
import os
import signal

import structlog
from elasticsearch import AsyncElasticsearch

from app.config import get_settings
from app.core.elasticsearch import create_es_client, ensure_tenant_index
from app.core.redis_client import create_redis_client

logger = structlog.get_logger(__name__)

_CONSUMER_GROUP = "indexing-workers"
_CONSUMER_NAME = f"worker-{os.getpid()}"
_BATCH_SIZE = 50
_IDLE_SLEEP_SECONDS = 1.0
_ERROR_SLEEP_SECONDS = 5.0


async def _process_message(
    es: AsyncElasticsearch,
    settings,
    tenant_id: str,
    doc_id: str,
    payload: dict,
) -> None:
    await ensure_tenant_index(tenant_id, es, settings)
    await es.index(
        index=settings.index_name(tenant_id),
        id=doc_id,
        document=payload,
        refresh=False,
    )
    logger.debug("worker_indexed_document", tenant_id=tenant_id, doc_id=doc_id)


async def run_worker() -> None:
    settings = get_settings()
    es = create_es_client(settings)
    redis = create_redis_client(settings)
    running = True

    def _handle_shutdown(sig, frame):
        nonlocal running
        logger.info("worker_shutdown_signal", signal=sig)
        running = False

    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)

    logger.info("worker_started", consumer=_CONSUMER_NAME)

    seen_streams: set[str] = set()

    while running:
        try:
            active_keys: list[str] = []
            async for key in redis.scan_iter("indexing:*", count=100):
                active_keys.append(key)

            for stream_key in active_keys:
                if stream_key not in seen_streams:
                    try:
                        await redis.xgroup_create(stream_key, _CONSUMER_GROUP, id="0", mkstream=True)
                    except Exception:
                        pass  # Group already exists
                    seen_streams.add(stream_key)
                    logger.info("worker_joined_stream", stream=stream_key)

                messages = await redis.xreadgroup(
                    _CONSUMER_GROUP,
                    _CONSUMER_NAME,
                    {stream_key: ">"},
                    count=_BATCH_SIZE,
                    block=0,
                )

                if not messages:
                    continue

                for _, entries in messages:
                    ack_ids = []
                    for msg_id, fields in entries:
                        tenant_id = stream_key.split(":", 1)[1]
                        try:
                            doc_id = fields["doc_id"]
                            payload = json.loads(fields["payload"])
                            await _process_message(es, settings, tenant_id, doc_id, payload)
                            ack_ids.append(msg_id)
                        except (KeyError, json.JSONDecodeError) as exc:
                            # Malformed message — acknowledge to avoid infinite retry of bad data
                            logger.error(
                                "worker_malformed_message",
                                msg_id=msg_id,
                                tenant_id=tenant_id,
                                error=type(exc).__name__,
                            )
                            ack_ids.append(msg_id)
                        except Exception as exc:
                            # Transient error — do not ack; will be retried on next run
                            logger.error(
                                "worker_message_failed",
                                msg_id=msg_id,
                                tenant_id=tenant_id,
                                error=type(exc).__name__,
                            )

                    if ack_ids:
                        await redis.xack(stream_key, _CONSUMER_GROUP, *ack_ids)

        except Exception as exc:
            logger.error("worker_loop_error", error=type(exc).__name__)
            await asyncio.sleep(_ERROR_SLEEP_SECONDS)
            continue

        await asyncio.sleep(_IDLE_SLEEP_SECONDS)

    await es.close()
    await redis.aclose()
    logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(run_worker())
