import structlog
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.config import get_settings

logger = structlog.get_logger(__name__)

EXCLUDED_PATHS = frozenset({"/health", "/metrics", "/docs", "/openapi.json", "/redoc"})

_429_BODY = b'{"detail":"Rate limit exceeded"}'

# Lua script: atomically INCR and set TTL on the first increment.
# This eliminates the TOCTOU race between INCR and EXPIRE.
_RATE_LIMIT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return current
"""


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Per-tenant fixed-window rate limiter.
    Window: 1 second. Limit: settings.default_rate_limit_rps per tenant.
    Uses an atomic Lua script to avoid the INCR/EXPIRE race condition.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in EXCLUDED_PATHS:
            return await call_next(request)

        tenant_id = getattr(request.state, "tenant_id", None)
        if not tenant_id:
            return await call_next(request)

        settings = get_settings()
        redis = request.app.state.redis
        limit = settings.default_rate_limit_rps
        key = f"rate:{tenant_id}"

        try:
            count = await redis.eval(_RATE_LIMIT_SCRIPT, 1, key, 1)
        except Exception:
            # Redis unavailable: degrade gracefully, allow request through
            logger.error("rate_limiter_redis_error", tenant_id=tenant_id)
            return await call_next(request)

        count = int(count)
        remaining = max(0, limit - count)

        if count > limit:
            logger.warning("rate_limit_exceeded", tenant_id=tenant_id)
            return Response(
                content=_429_BODY,
                status_code=429,
                media_type="application/json",
                headers={
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                    "Retry-After": "1",
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response
