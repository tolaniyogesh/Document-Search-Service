from fastapi import APIRouter, Depends, HTTPException, status
from elasticsearch import AsyncElasticsearch
import redis.asyncio as aioredis

from app.config import get_settings
from app.core.circuit_breaker import CircuitBreaker
from app.core.security import is_valid_doc_id
from app.dependencies import get_es, get_redis, get_tenant_id
from app.models.document import DeleteResponse, DocumentCreate, DocumentRecord, DocumentResponse
from app.services import document_service

router = APIRouter(prefix="/documents", tags=["documents"])

_es_breaker = CircuitBreaker(name="elasticsearch", failure_threshold=5, recovery_timeout=30.0)


def _validate_doc_id(doc_id: str) -> None:
    if not is_valid_doc_id(doc_id):
        raise HTTPException(status_code=400, detail="Invalid document ID format")


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_202_ACCEPTED)
async def index_document(
    doc: DocumentCreate,
    tenant_id: str = Depends(get_tenant_id),
    es: AsyncElasticsearch = Depends(get_es),
    redis: aioredis.Redis = Depends(get_redis),
):
    settings = get_settings()
    return await _es_breaker.call(
        document_service.index_document, tenant_id, doc, es, redis, settings
    )


@router.get("/{doc_id}", response_model=DocumentRecord)
async def get_document(
    doc_id: str,
    tenant_id: str = Depends(get_tenant_id),
    es: AsyncElasticsearch = Depends(get_es),
):
    _validate_doc_id(doc_id)
    settings = get_settings()
    return await _es_breaker.call(
        document_service.get_document, tenant_id, doc_id, es, settings
    )


@router.delete("/{doc_id}", response_model=DeleteResponse)
async def delete_document(
    doc_id: str,
    tenant_id: str = Depends(get_tenant_id),
    es: AsyncElasticsearch = Depends(get_es),
    redis: aioredis.Redis = Depends(get_redis),
):
    _validate_doc_id(doc_id)
    settings = get_settings()
    return await _es_breaker.call(
        document_service.delete_document, tenant_id, doc_id, es, redis, settings
    )
