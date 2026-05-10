import jwt
import structlog
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.config import get_settings
from app.core.security import is_valid_tenant_id

logger = structlog.get_logger(__name__)

EXCLUDED_PATHS = frozenset({"/health", "/metrics", "/docs", "/openapi.json", "/redoc"})

_401_MISSING = b'{"detail":"Authentication required"}'
_401_EXPIRED = b'{"detail":"Token expired"}'
_401_INVALID = b'{"detail":"Invalid token"}'
_403_MISMATCH = b'{"detail":"Forbidden"}'
_400_TENANT = b'{"detail":"Invalid tenant identifier"}'


def _json_response(body: bytes, status: int) -> Response:
    return Response(content=body, status_code=status, media_type="application/json")


class TenantAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in EXCLUDED_PATHS:
            return await call_next(request)

        settings = get_settings()
        tenant_id: str | None = None

        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
            try:
                payload = jwt.decode(
                    token,
                    settings.jwt_secret.get_secret_value(),
                    # Explicitly enumerate safe algorithms; never allow "none"
                    algorithms=[settings.jwt_algorithm],
                    options={
                        "require": ["exp", "tenant_id"],
                        "verify_exp": True,
                    },
                )
            except jwt.ExpiredSignatureError:
                return _json_response(_401_EXPIRED, 401)
            except jwt.InvalidTokenError:
                return _json_response(_401_INVALID, 401)

            raw_tenant = payload.get("tenant_id")
            if not isinstance(raw_tenant, str) or not raw_tenant:
                return _json_response(_401_INVALID, 401)
            tenant_id = raw_tenant

        # X-Tenant-ID header: accepted in development only; in production must match JWT claim.
        # This lets curl demos work without a JWT while enforcing JWT in production.
        header_tenant = request.headers.get("X-Tenant-ID", "").strip()
        if header_tenant:
            if settings.is_production and tenant_id is None:
                # In production, bare X-Tenant-ID without JWT is not allowed
                return _json_response(_401_MISSING, 401)
            if tenant_id is not None and tenant_id != header_tenant:
                # JWT tenant must match declared header tenant
                return _json_response(_403_MISMATCH, 403)
            if tenant_id is None:
                tenant_id = header_tenant

        if not tenant_id:
            return _json_response(_401_MISSING, 401)

        if not is_valid_tenant_id(tenant_id):
            logger.warning("invalid_tenant_id_rejected", path=request.url.path)
            return _json_response(_400_TENANT, 400)

        request.state.tenant_id = tenant_id
        return await call_next(request)
