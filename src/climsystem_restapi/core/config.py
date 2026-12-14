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

    # Report generation (POST /reports). The API stores the job in Blob and
    # sends it to a Storage Queue; the report worker (Container Apps Job) picks
    # it up. Leave the connection string empty in Azure: managed identity is
    # used with the account URLs. It is only for local runs against Azurite.
    report_storage_account_url: str = ""
    report_queue_account_url: str = ""
    report_storage_connection_string: str = ""
    report_container_name: str = "reports"
    report_queue_name: str = "report-jobs"
    report_max_sites: int = 200
    report_sas_expiry_minutes: int = 15
    report_user_header: str = "X-User-Id"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()