from functools import lru_cache

from pydantic import Field, AliasChoices
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    project_name: str = "ClimSystem Rest API"
    project_version: str = Field(default="0.1.0", validation_alias=AliasChoices("PROJECT_VERSION", "project_version"))
    environment: str = Field(default="local")
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    reload: bool = False
    api_v1_prefix: str = "/api/v1"
    database_url: str = "sqlite:///./climsystem.db"
    azure_storage_account_url: str = "https://climsystemdatadev.blob.core.windows.net/"
    azure_storage_container_name: str = "climsystemdatafiledev"
    api_keys: list[str] = Field(default_factory=list)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()