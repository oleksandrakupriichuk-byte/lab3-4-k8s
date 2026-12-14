from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False)

    database_url: str
    pagination_default_limit: int
    pagination_max_limit: int
    db_pool_size: int
    pod_name: str | None = None
    startup_delay_s: float = 0


@lru_cache
def get_settings() -> Settings:
    return Settings()
