from datetime import date
from functools import lru_cache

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
