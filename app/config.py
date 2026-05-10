from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SAFE_JWT_ALGORITHMS = frozenset({"HS256", "HS384", "HS512", "RS256", "RS384", "RS512"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Infrastructure
    elasticsearch_url: str = "http://localhost:9200"
    redis_url: str = "redis://localhost:6379"

    # Security — no defaults for secrets; must be supplied via env
    jwt_secret: SecretStr = Field(..., description="JWT signing secret; min 32 chars")
    jwt_algorithm: str = Field("HS256", description="JWT algorithm")

    # Application
    environment: Literal["development", "staging", "production"] = "development"
    cache_ttl_seconds: int = Field(60, ge=1, le=3600)
    default_rate_limit_rps: int = Field(100, ge=1, le=10_000)
    index_prefix: str = Field("docs", pattern=r"^[a-z][a-z0-9_]{0,19}$")
    es_refresh_policy: Literal["true", "false", "wait_for"] = "wait_for"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    app_version: str = "1.0.0"

    # Limits
    max_content_length_chars: int = Field(1_000_000, ge=1)
    max_query_length: int = Field(512, ge=1, le=2048)
    max_tags_per_query: int = Field(20, ge=1, le=100)
    body_size_limit_bytes: int = Field(10 * 1024 * 1024, ge=1)  # 10 MB
    stream_max_len: int = Field(100_000, ge=1000)

    # CORS — restrict in production
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @field_validator("jwt_algorithm")
    @classmethod
    def validate_algorithm(cls, v: str) -> str:
        if v not in _SAFE_JWT_ALGORITHMS:
            raise ValueError(f"Unsafe JWT algorithm '{v}'. Allowed: {sorted(_SAFE_JWT_ALGORITHMS)}")
        return v

    @field_validator("jwt_secret")
    @classmethod
    def validate_secret_strength(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("jwt_secret must be at least 32 characters")
        return v

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.environment == "production":
            if self.elasticsearch_url.startswith("http://"):
                raise ValueError("Production requires HTTPS for Elasticsearch URL")
            if self.allowed_origins == ["http://localhost:3000"]:
                raise ValueError("Production requires explicit ALLOWED_ORIGINS")
        return self

    def index_name(self, tenant_id: str) -> str:
        return f"{self.index_prefix}_{tenant_id}"

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
