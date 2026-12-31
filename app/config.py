from datetime import date
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    db_host: str = "127.0.0.1"
    db_port: int = 5433
    db_user: str = "supportdesk"
    db_name: str = "supportdesk"
    postgres_password: SecretStr
    demo_today: date = date(2026, 12, 31)

    session_secret: SecretStr
    access_code: SecretStr
    admin_password: SecretStr
    cookie_secure: bool = False

    llm_base_url: str = "http://127.0.0.1:8080/v1"
    llm_api_key: SecretStr = SecretStr("not-needed")
    llm_model: str = "local"
    llm_timeout: float = 60
    agent_thinking: bool = False
    agent_max_steps: int = 5
    prompt_version: str = "v2"
    # Always show the model the customer's orders and matching policies.
    auto_context: bool = True
    search_mode: Literal["vector", "hybrid"] = "hybrid"
    search_top_k: int = 4

    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_base_url: str = "https://cloud.langfuse.com"

    chats_per_minute: int = 20
    chats_per_day: int = 1000

    def url_for(self, database: str) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.postgres_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=database,
        )

    @property
    def database_url(self) -> URL:
        return self.url_for(self.db_name)


@lru_cache
def get_settings() -> Settings:
    return Settings()
