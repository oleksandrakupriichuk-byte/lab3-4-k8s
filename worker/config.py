from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False)

    database_url: str
    web_base_url: str
    lease_seconds: float
    poll_interval_ms: float
    worker_id: str
    q_lo: float
    q_hi: float
    fail_rate: float = 0.0
    slice_size: int = 256
    claim_mode: str = "atomic"
    skip_locked: bool = True
    termination_grace_period_s: float = 30.0


@lru_cache
def get_worker_config() -> WorkerConfig:
    return WorkerConfig()
