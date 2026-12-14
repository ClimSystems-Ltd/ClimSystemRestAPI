from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    """Report worker settings, from environment variables (or a local .env)."""

    # Storage: same account/container/queue as the API (REPORT_* names on both).
    report_storage_account_url: str = ""
    report_queue_account_url: str = ""
    # Local runs against Azurite only; in Azure the managed identity is used.
    report_storage_connection_string: str = ""
    report_container_name: str = "reports"
    report_queue_name: str = "report-jobs"
    report_poison_queue_name: str = "report-jobs-poison"
    # Client id of the job's user-assigned managed identity (not AZURE_CLIENT_ID,
    # which the Key Vault secrets of the API app already use for other things).
    managed_identity_client_id: str = ""

    # A message stays invisible this long while a job runs. It must be longer
    # than the job's replica timeout, or a second execution picks it up.
    visibility_timeout_seconds: int = 4 * 3600
    # Delay before a failed job is retried, and attempts before giving up.
    retry_delay_seconds: int = 60
    max_attempts: int = 3

    # Climate data API. The key comes from Key Vault (secret climate-api-key).
    climate_api_url: str = ""
    climate_api_data_path: str = "/api/v1/files/data/read"
    climate_api_index_path: str = ""
    climate_api_key: str = Field(default="", repr=False)
    climate_api_timeout_seconds: int = 300
    climate_api_sites_per_call: int = 50
    climate_api_zarr_path: list[str] = Field(default_factory=list)
    # Local development: read *_Data.nc / *_Score.nc / *_Change.nc from a folder
    # instead of calling the API.
    climate_data_dir: str = ""

    # Satellite base maps on the cover (Esri World Imagery tiles).
    report_basemaps: bool = True
    work_dir: str = "/tmp/report-worker"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache(maxsize=1)
def get_settings() -> WorkerSettings:
    return WorkerSettings()
