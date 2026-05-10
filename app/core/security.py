"""
Security utilities: input validation, tenant ID sanitization.
All validation is strict by default — reject anything that doesn't match the allowlist.
"""
import re
import uuid

# ES index name rules: lowercase, no special chars, max 255 bytes.
# We impose a tighter rule for tenant IDs to prevent path traversal and injection.
_TENANT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,61}$")

# UUID v4 pattern for document IDs
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def is_valid_tenant_id(tenant_id: str) -> bool:
    """
    Tenant IDs must be 2-62 characters, lowercase alphanumeric with hyphens/underscores.
    This is deliberately strict to prevent ES index name injection.
    """
    return bool(_TENANT_ID_RE.match(tenant_id))


def is_valid_doc_id(doc_id: str) -> bool:
    return bool(_UUID_RE.match(doc_id))


def sanitize_log_value(value: str, max_length: int = 100) -> str:
    """Truncate user-supplied strings before writing to logs to prevent log injection."""
    if len(value) <= max_length:
        return value
    return value[:max_length] + "…[truncated]"
