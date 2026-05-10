import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.middleware.auth import TenantAuthMiddleware
from app.api.middleware.rate_limit import RateLimitMiddleware
from app.api.routes import documents, health, search
from app.config import get_settings
from app.core.elasticsearch import create_es_client
from app.core.redis_client import create_redis_client

structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.stdlib.add_log_level,
        structlog.processors.JSONRenderer(),
    ]
)

logger = structlog.get_logger(__name__)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds security-relevant response headers to every response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'none'"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=()"
        return response


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Generates a server-side request ID; never trusts the client-supplied value."""

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Rejects requests whose Content-Length exceeds the configured limit."""

    async def dispatch(self, request: Request, call_next) -> Response:
        settings = get_settings()
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > settings.body_size_limit_bytes:
            return Response(
                content=b'{"detail":"Request body too large"}',
                status_code=413,
                media_type="application/json",
            )
        return await call_next(request)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.es = create_es_client(settings)
    app.state.redis = create_redis_client(settings)
    logger.info("service_started", version=settings.app_version, environment=settings.environment)
    yield
    await app.state.es.close()
    await app.state.redis.aclose()
    logger.info("service_stopped")


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="Distributed Document Search Service",
        version=settings.app_version,
        description="Enterprise-grade multi-tenant document search with sub-second response times.",
        lifespan=lifespan,
        # Disable Swagger/ReDoc in production — they expose the API surface to unauthenticated users
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    # Middleware stack — Starlette applies in LIFO order (last added = first to execute).
    # Execution order on request:
    #   RequestIDMiddleware → SecurityHeadersMiddleware → TenantAuthMiddleware
    #   → RateLimitMiddleware → BodySizeLimitMiddleware → CORSMiddleware → route handler
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "X-Tenant-ID", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "X-RateLimit-Limit", "X-RateLimit-Remaining", "Retry-After"],
    )
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(TenantAuthMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestIDMiddleware)

    app.include_router(health.router)
    app.include_router(documents.router)
    app.include_router(search.router)

    Instrumentator().instrument(app).expose(app, endpoint="/metrics")

    return app


app = create_app()
