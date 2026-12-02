"""Runtime configuration. Everything comes from environment variables (see .env.example)."""

from datetime import UTC, date, datetime
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database (SQLAlchemy URL form; the psycopg DSN is derived from it).
    database_url: str = "postgresql+psycopg://talent:talent@localhost:5432/talent"

    # Model. Changing provider settings is a config change, never a code change.
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-5-5"
    llm_effort: str = "medium"
    llm_writer_effort: str = "medium"
    llm_verifier_model: str = "claude-haiku-5-5"
    llm_verifier_effort: str = "low"
    llm_max_tokens_per_turn: int = 4000

    # Demo login (single shared account) and cookie signing.
    auth_username: str = "demo"
    auth_password: str = "change-me"
    # Optional second login, role "brand": no approvals, profile or Inspector.
    # Empty password = disabled.
    brand_username: str = "brand"
    brand_password: str = ""
    session_secret: str = "dev-only-change-me"
    # Start with the default credentials only when this is explicitly on (local development).
    allow_insecure_defaults: bool = False

    # Cost guard: brand messages allowed per hour for the whole demo.
    max_messages_per_hour: int = 120

    # Test hook: pin "today" so date rules are deterministic. Empty = real date.
    today_override: str = Field(default="", description="ISO date, e.g. 2026-12-01")

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, v: str) -> str:
        """Hosts hand out postgres:// or postgresql:// URLs; the app talks psycopg 3."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix) :]
        return v

    @property
    def psycopg_dsn(self) -> str:
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")

    def today(self) -> date:
        return (
            date.fromisoformat(self.today_override)
            if self.today_override
            else datetime.now(UTC).date()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
