"""Report job storage (Azure Blob) and hand-off to the worker (Azure Storage Queue).

Blob layout, in the ``reports`` container, one folder per job:

    {user_id}/{job_id}/request.json   the request as received
    {user_id}/{job_id}/job.json       the canonical job (same JSON as the queue message)
    {user_id}/{job_id}/status.json    status, progress, error; written by API and worker
    {user_id}/{job_id}/reports.zip    the result, written by the worker

The queue message body is the canonical job JSON itself, so the worker needs
nothing else to start. In Azure both clients authenticate with the app's
system-assigned managed identity, like the existing blob reader.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from azure.core.exceptions import ResourceNotFoundError

from climsystem_restapi.core.config import settings

QUEUE_MESSAGE_LIMIT_BYTES = 64 * 1024


def utcnow() -> datetime:
    return datetime.now(UTC)


def job_prefix(user_id: str, job_id: str) -> str:
    return f"{user_id}/{job_id}"


class ReportJobBackend(Protocol):
    def put_json(self, blob_name: str, payload: dict[str, Any]) -> None: ...

    def get_json(self, blob_name: str) -> dict[str, Any] | None: ...

    def send_message(self, body: str) -> None: ...

    def download_url(self, blob_name: str, expires_at: datetime) -> str: ...


class AzureReportJobBackend:
    """Blob + Queue clients, created lazily so the app starts without Azure access."""

    def __init__(
        self,
        blob_account_url: str,
        queue_account_url: str,
        container_name: str,
        queue_name: str,
        connection_string: str = "",
    ) -> None:
        self._blob_account_url = blob_account_url
        self._queue_account_url = queue_account_url
        self._container_name = container_name
        self._queue_name = queue_name
        self._connection_string = connection_string
        self._blob_service = None
        self._queue_client = None

    def _credential(self):
        from azure.identity import ManagedIdentityCredential

        return ManagedIdentityCredential()

    @property
    def blob_service(self):
        if self._blob_service is None:
            from azure.storage.blob import BlobServiceClient

            if self._connection_string:
                self._blob_service = BlobServiceClient.from_connection_string(
                    self._connection_string
                )
            elif self._blob_account_url:
                self._blob_service = BlobServiceClient(
                    account_url=self._blob_account_url, credential=self._credential()
                )
            else:
                raise ValueError("Report storage is not configured")
        return self._blob_service

    @property
    def queue_client(self):
        if self._queue_client is None:
            from azure.storage.queue import QueueClient

            if self._connection_string:
                self._queue_client = QueueClient.from_connection_string(
                    self._connection_string, self._queue_name
                )
            elif self._queue_account_url:
                self._queue_client = QueueClient(
                    account_url=self._queue_account_url,
                    queue_name=self._queue_name,
                    credential=self._credential(),
                )
            else:
                raise ValueError("Report queue is not configured")
        return self._queue_client

    def put_json(self, blob_name: str, payload: dict[str, Any]) -> None:
        from azure.storage.blob import ContentSettings

        self.blob_service.get_blob_client(self._container_name, blob_name).upload_blob(
            json.dumps(payload, default=str).encode("utf-8"),
            overwrite=True,
            content_settings=ContentSettings(content_type="application/json"),
        )

    def get_json(self, blob_name: str) -> dict[str, Any] | None:
        client = self.blob_service.get_blob_client(self._container_name, blob_name)
        try:
            return json.loads(client.download_blob().readall())
        except ResourceNotFoundError:
            return None

    def send_message(self, body: str) -> None:
        self.queue_client.send_message(body)

    def download_url(self, blob_name: str, expires_at: datetime) -> str:
        from azure.storage.blob import BlobSasPermissions, generate_blob_sas

        service = self.blob_service
        starts_at = utcnow() - timedelta(minutes=5)
        kwargs: dict[str, Any] = {}
        if service.credential is not None and hasattr(
            service.credential, "account_key"
        ):
            kwargs["account_key"] = service.credential.account_key
        else:
            kwargs["user_delegation_key"] = service.get_user_delegation_key(
                starts_at, expires_at
            )
        filename = blob_name.rsplit("/", 1)[-1]
        token = generate_blob_sas(
            account_name=service.account_name,
            container_name=self._container_name,
            blob_name=blob_name,
            permission=BlobSasPermissions(read=True),
            start=starts_at,
            expiry=expires_at,
            content_disposition=f'attachment; filename="{filename}"',
            **kwargs,
        )
        return f"{service.url.rstrip('/')}/{self._container_name}/{blob_name}?{token}"


class ReportJobService:
    def __init__(self, backend: ReportJobBackend) -> None:
        self._backend = backend

    def submit(
        self, job: dict[str, Any], raw_request: dict[str, Any]
    ) -> dict[str, Any]:
        """Store the job and its first status, then queue it. Returns the status."""
        prefix = job_prefix(job["user_id"], job["job_id"])
        now = utcnow().isoformat()
        status = {
            "job_id": job["job_id"],
            "user_id": job["user_id"],
            "report_type": job["report_type"],
            "status": "queued",
            "progress": {"done": 0, "total": len(job["sites"])},
            "created_at": now,
            "updated_at": now,
            "attempts": 0,
            "files": [],
        }
        self._backend.put_json(f"{prefix}/request.json", raw_request)
        self._backend.put_json(f"{prefix}/job.json", job)
        self._backend.put_json(f"{prefix}/status.json", status)
        try:
            self._backend.send_message(encode_job_message(job))
        except Exception as exc:
            status.update(
                status="failed",
                error="Could not queue the job; please submit it again.",
                updated_at=utcnow().isoformat(),
            )
            self._backend.put_json(f"{prefix}/status.json", status)
            raise QueueUnavailableError(str(exc)) from exc
        return status

    def get_status(self, user_id: str, job_id: str) -> dict[str, Any] | None:
        return self._backend.get_json(f"{job_prefix(user_id, job_id)}/status.json")

    def download_url(
        self, user_id: str, job_id: str, blob: str
    ) -> tuple[str, datetime]:
        expires_at = utcnow() + timedelta(minutes=settings.report_sas_expiry_minutes)
        name = f"{job_prefix(user_id, job_id)}/{blob}"
        return self._backend.download_url(name, expires_at), expires_at


class QueueUnavailableError(RuntimeError):
    pass


def encode_job_message(job: dict[str, Any]) -> str:
    return json.dumps(job, separators=(",", ":"), default=str)


def message_size(job: dict[str, Any]) -> int:
    return len(encode_job_message(job).encode("utf-8"))


_backend: AzureReportJobBackend | None = None


def get_report_job_service() -> ReportJobService:
    global _backend
    if _backend is None:
        _backend = AzureReportJobBackend(
            blob_account_url=settings.report_storage_account_url,
            queue_account_url=settings.report_queue_account_url,
            container_name=settings.report_container_name,
            queue_name=settings.report_queue_name,
            connection_string=settings.report_storage_connection_string,
        )
    return ReportJobService(_backend)
