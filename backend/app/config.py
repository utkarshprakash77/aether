from __future__ import annotations
from functools import lru_cache
from pathlib import Path
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET = "dev-only-insecure-secret-change-me-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AETHER_", env_file=(".env", "../.env"), extra="ignore")

    env: str = "dev"
    database_url: str = "sqlite:///./data/aether.db"
    data_dir: Path = Path("./data")
    jwt_secret: str = DEFAULT_SECRET
    jwt_alg: str = "HS256"
    jwt_ttl_minutes: int = 60
    redis_url: str | None = None
    kafka_bootstrap: str | None = None
    kafka_topic: str = "aether.transactions"
    llm_provider: str = "none"          # none | anthropic | openai
    llm_api_key: str | None = None
    llm_model: str = "claude-sonnet-5-5"
    llm_base_url: str | None = None
    seed_password: str | None = None
    checkpoint_db: str | None = None

    @model_validator(mode="after")
    def _guard(self):
        if self.env != "dev" and (self.jwt_secret == DEFAULT_SECRET or len(self.jwt_secret) < 32):
            raise ValueError("AETHER_JWT_SECRET must be set to a strong value when AETHER_ENV != dev")
        return self

    @property
    def synth_dir(self) -> Path: return self.data_dir / "synth"
    @property
    def model_dir(self) -> Path: return self.data_dir / "models"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return s
