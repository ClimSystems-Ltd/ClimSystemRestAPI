"""Report generation endpoints.

POST /reports           validate, store and queue a report job -> 202
GET  /reports/types     report types and the fields each one needs
GET  /reports/{job_id}  status and progress; a short-lived download link when done

The API is an internal backend of the Climate Insights CSRD web app. The web
app passes the signed-in user's id in the ``X-User-Id`` header (name set by
REPORT_USER_HEADER); a user can only read their own jobs.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from climsystem_restapi.core.config import settings
from climsystem_restapi.schemas.reports import (
    JOB_SCHEMA_VERSION,
    FieldError,
    ReportJobAccepted,
    ReportJobStatus,
    ReportRequest,
    SiteIn,
    ValidationErrorResponse,
)
from climsystem_restapi.services.report_jobs import (
    QUEUE_MESSAGE_LIMIT_BYTES,
    QueueUnavailableError,
    ReportJobService,
    get_report_job_service,
    message_size,
    utcnow,
)
from climsystem_restapi.services.report_types import (
    describe_report_types,
    get_report_type,
)

router = APIRouter()
logger = logging.getLogger(__name__)

_USER_ID = re.compile(r"^[A-Za-z0-9._@\-]{1,128}$")
_JOB_ID = re.compile(r"^[0-9a-f]{32}$")


def _request_schema() -> dict:
    schema = ReportRequest.model_json_schema()
    site = SiteIn.model_json_schema()
    schema["properties"]["sites"]["items"] = {
        k: v for k, v in site.items() if k not in {"title"}
    }
    return schema


_REQUEST_SCHEMA = _request_schema()


def current_user_id(request: Request) -> str:
    user_id = (request.headers.get(settings.report_user_header) or "").strip()
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Missing {settings.report_user_header} header",
        )
    if not _USER_ID.match(user_id) or user_id in {".", ".."}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {settings.report_user_header} header",
        )
    return user_id


def _errors_from(
    exc: ValidationError, site: int | None = None, prefix: str = ""
) -> list[FieldError]:
    out = []
    for err in exc.errors():
        loc = list(err["loc"])
        site_index = site
        if (
            site_index is None
            and len(loc) >= 2
            and loc[0] == "sites"
            and isinstance(loc[1], int)
        ):
            site_index = loc[1]
            loc = loc[2:]
        field = ".".join(str(p) for p in loc)
        if prefix:
            field = f"{prefix}.{field}" if field else prefix
        message = err["msg"].removeprefix("Value error, ")
        out.append(FieldError(site=site_index, field=field or "body", message=message))
    return out


def _bad_request(errors: list[FieldError]) -> JSONResponse:
    body = ValidationErrorResponse(errors=errors)
    return JSONResponse(status_code=400, content=body.model_dump())


@router.get("/types", summary="Report types and the fields they need")
def list_report_types() -> list[dict]:
    return describe_report_types()


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ReportJobAccepted,
    responses={400: {"model": ValidationErrorResponse}},
    summary="Request a report; it is generated in the background",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _REQUEST_SCHEMA}},
        }
    },
)
async def create_report(
    request: Request,
    user_id: str = Depends(current_user_id),
    jobs: ReportJobService = Depends(get_report_job_service),  # noqa: B008
):
    try:
        raw: Any = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _bad_request([FieldError(field="body", message="Body must be JSON")])
    if not isinstance(raw, dict):
        return _bad_request(
            [FieldError(field="body", message="Body must be a JSON object")]
        )

    try:
        req = ReportRequest.model_validate(raw)
    except ValidationError as exc:
        return _bad_request(_errors_from(exc))

    spec = get_report_type(req.report_type)
    if spec is None:
        return _bad_request(
            [
                FieldError(
                    field="report_type",
                    message="Unknown report type; see GET /reports/types",
                )
            ]
        )

    if len(req.sites) > settings.report_max_sites:
        return _bad_request(
            [
                FieldError(
                    field="sites",
                    message=(
                        f"At most {settings.report_max_sites} sites per request; "
                        f"got {len(req.sites)}"
                    ),
                )
            ]
        )

    errors: list[FieldError] = []
    try:
        options = spec.options.model_validate(req.options).model_dump()
    except ValidationError as exc:
        errors += _errors_from(exc, prefix="options")
        options = {}

    sites = []
    for index, raw_site in enumerate(req.sites):
        if not isinstance(raw_site, dict):
            errors.append(
                FieldError(
                    site=index, field="site", message="Each site must be a JSON object"
                )
            )
            continue
        site = props = None
        try:
            site = SiteIn.model_validate(raw_site)
        except ValidationError as exc:
            errors += _errors_from(exc, site=index)
        raw_props = (
            raw_site.get("properties")
            if isinstance(raw_site.get("properties"), dict)
            else {}
        )
        try:
            props = spec.site_properties.model_validate(raw_props).model_dump()
        except ValidationError as exc:
            errors += _errors_from(exc, site=index, prefix="properties")
        if site is None or props is None:
            continue
        sites.append(
            {
                "index": index,
                "name": site.name or f"Site {index + 1}",
                "lat": round(site.lat, 6),
                "lon": round(site.lon, 6),
                "properties": props,
            }
        )
    if errors:
        return _bad_request(errors)

    job_id = uuid.uuid4().hex
    job = {
        "schema_version": JOB_SCHEMA_VERSION,
        "job_id": job_id,
        "report_type": spec.key,
        "user_id": user_id,
        "created_at": utcnow().isoformat(),
        "options": options,
        "sites": sites,
    }
    if message_size(job) > QUEUE_MESSAGE_LIMIT_BYTES:
        return _bad_request(
            [
                FieldError(
                    field="sites",
                    message=(
                        "Request is too large for one job; "
                        "send fewer sites or shorter names"
                    ),
                )
            ]
        )

    try:
        jobs.submit(job, raw)
    except QueueUnavailableError:
        logger.exception("Could not queue report job %s", job_id)
        raise HTTPException(
            status_code=503, detail="Report queue unavailable, try again"
        ) from None
    except ValueError as exc:  # storage not configured
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    logger.info(
        "Queued report job %s (%s, %d sites) for %s",
        job_id,
        spec.key,
        len(sites),
        user_id,
    )
    return ReportJobAccepted(
        job_id=job_id,
        status="queued",
        status_url=str(request.url_for("get_report", job_id=job_id).path),
        sites=len(sites),
    )


@router.get(
    "/{job_id}",
    name="get_report",
    response_model=ReportJobStatus,
    summary="Status of a report job, with a download link once it has succeeded",
)
def get_report(
    job_id: str,
    user_id: str = Depends(current_user_id),
    jobs: ReportJobService = Depends(get_report_job_service),  # noqa: B008
    include_download: bool = True,
) -> ReportJobStatus:
    not_found = HTTPException(status_code=404, detail="Report job not found")
    if not _JOB_ID.match(job_id):
        raise not_found
    try:
        record = jobs.get_status(user_id, job_id)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if record is None or record.get("user_id") != user_id:
        raise not_found

    result = ReportJobStatus.model_validate(record)
    if include_download and result.status == "succeeded" and record.get("output_blob"):
        url, expires_at = jobs.download_url(user_id, job_id, record["output_blob"])
        result.download_url = url
        result.download_expires_at = expires_at
    return result
