"""Configuration shared by the API, relay and worker."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Load local development settings or environment overrides."""

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: SecretStr
    jwt_secret: str = Field(min_length=32, repr=False)
    redis_url: str
    s3_endpoint: str
    s3_bucket: str
    s3_access_key: str
    s3_secret_key: SecretStr
    web_origin: str
    cookie_secure: bool = True
    clam_host: str
    clam_port: int
    smtp_host: str
    smtp_port: int
    smtp_from: str


@lru_cache
def settings() -> Settings:
    """Return process-local settings."""
    return Settings()