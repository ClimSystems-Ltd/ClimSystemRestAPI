"""Request and response models for report generation (POST /reports).

The web app sends one JSON request per report job. Fields every report needs
(name, lat, lon) sit at the top level of each site; fields that only some
report types need go in the site's ``properties`` and are checked against the
schema of the chosen ``report_type`` (see ``services/report_types.py``).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

JOB_SCHEMA_VERSION = 1


class SiteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    properties: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        return value or None


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_type: str = Field(min_length=1, max_length=64)
    options: dict[str, Any] = Field(default_factory=dict)
    # Each site is validated on its own (SiteIn + the report type's properties)
    # so that one 400 response lists the errors of every row.
    sites: list[dict[str, Any]] = Field(min_length=1)


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class Progress(BaseModel):
    done: int = 0
    total: int = 0


class ReportJobAccepted(BaseModel):
    job_id: str
    status: JobStatus
    status_url: str
    sites: int


class ReportJobStatus(BaseModel):
    job_id: str
    report_type: str
    status: JobStatus
    progress: Progress
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    files: list[str] = Field(default_factory=list)
    download_url: str | None = None
    download_expires_at: datetime | None = None


class FieldError(BaseModel):
    site: int | None = None
    field: str
    message: str


class ValidationErrorResponse(BaseModel):
    detail: str = "Invalid report request"
    errors: list[FieldError]
