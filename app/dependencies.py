from fastapi import Request
from elasticsearch import AsyncElasticsearch
import redis.asyncio as aioredis

from app.config import Settings, get_settings


def get_es(request: Request) -> AsyncElasticsearch:
    return request.app.state.es


def get_redis(request: Request) -> aioredis.Redis:
    return request.app.state.redis


def get_tenant_id(request: Request) -> str:
    return request.state.tenant_id
