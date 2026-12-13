from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    data_dir: str = "data"
    advertised_host: str | None = None
    fake_camera_url: str | None = None
    log_buffer_size: int = Field(default=500, ge=50, le=10000)
    timezone: str = "Asia/Phnom_Penh"


@lru_cache
def get_settings() -> Settings:
    return Settings()
