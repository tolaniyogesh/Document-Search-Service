from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field, field_validator, model_validator

_MAX_METADATA_KEYS = 50
_MAX_METADATA_VALUE_LEN = 1024
_MAX_METADATA_DEPTH = 2


def _check_metadata(value: dict[str, Any], depth: int = 0) -> None:
    if depth > _MAX_METADATA_DEPTH:
        raise ValueError(f"Metadata nesting exceeds maximum depth of {_MAX_METADATA_DEPTH}")
    if len(value) > _MAX_METADATA_KEYS:
        raise ValueError(f"Metadata must not have more than {_MAX_METADATA_KEYS} keys")
    for k, v in value.items():
        if not isinstance(k, str):
            raise ValueError("Metadata keys must be strings")
        if len(k) > 64:
            raise ValueError("Metadata key length must not exceed 64 characters")
        if isinstance(v, dict):
            _check_metadata(v, depth + 1)
        elif isinstance(v, list):
            if len(v) > 100:
                raise ValueError("Metadata list values must not exceed 100 elements")
            for item in v:
                if isinstance(item, dict):
                    _check_metadata(item, depth + 1)
                elif isinstance(item, str) and len(item) > _MAX_METADATA_VALUE_LEN:
                    raise ValueError(f"Metadata string values must not exceed {_MAX_METADATA_VALUE_LEN} characters")
        elif isinstance(v, str) and len(v) > _MAX_METADATA_VALUE_LEN:
            raise ValueError(f"Metadata string values must not exceed {_MAX_METADATA_VALUE_LEN} characters")


class DocumentCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=512)
    content: str = Field(..., min_length=1, max_length=1_000_000)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, v: dict[str, Any]) -> dict[str, Any]:
        _check_metadata(v)
        return v


class DocumentRecord(BaseModel):
    id: str
    tenant_id: str
    title: str
    content: str
    metadata: dict[str, Any]
    indexed_at: datetime


class DocumentResponse(BaseModel):
    id: str
    tenant_id: str
    status: str
    indexed_at: datetime


class DeleteResponse(BaseModel):
    id: str
    status: str = "deleted"
