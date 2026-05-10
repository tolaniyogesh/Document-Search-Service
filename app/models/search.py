from typing import Any
from pydantic import BaseModel, Field


class SearchHit(BaseModel):
    id: str
    score: float
    title: str
    highlight: dict[str, list[str]] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SearchResponse(BaseModel):
    query: str
    total: int
    page: int
    size: int
    took_ms: int
    cache_hit: bool = False
    hits: list[SearchHit] = Field(default_factory=list)
    facets: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
