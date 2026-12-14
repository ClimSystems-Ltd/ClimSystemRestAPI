"""Blob and Queue access for the worker (managed identity in Azure)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceNotFoundError

from report_worker.config import WorkerSettings


def utcnow() -> str:
    return datetime.now(UTC).isoformat()


class Storage:
    def __init__(self, settings: WorkerSettings) -> None:
        from azure.storage.blob import BlobServiceClient
        from azure.storage.queue import QueueClient

        self.settings = settings
        if settings.report_storage_connection_string:
            conn = settings.report_storage_connection_string
            self.blobs = BlobServiceClient.from_connection_string(conn)
            self.queue = QueueClient.from_connection_string(conn, settings.report_queue_name)
            self.poison = QueueClient.from_connection_string(conn, settings.report_poison_queue_name)
        else:
            from azure.identity import ManagedIdentityCredential

            kwargs = {}
            if settings.managed_identity_client_id:
                kwargs["client_id"] = settings.managed_identity_client_id
            credential = ManagedIdentityCredential(**kwargs)
            self.blobs = BlobServiceClient(settings.report_storage_account_url, credential=credential)
            self.queue = QueueClient(
                settings.report_queue_account_url, settings.report_queue_name, credential=credential
            )
            self.poison = QueueClient(
                settings.report_queue_account_url, settings.report_poison_queue_name, credential=credential
            )
        self.container = self.blobs.get_container_client(settings.report_container_name)

    # --- blobs -------------------------------------------------------------
    def get_json(self, name: str) -> dict[str, Any] | None:
        try:
            return json.loads(self.container.get_blob_client(name).download_blob().readall())
        except ResourceNotFoundError:
            return None

    def put_json(self, name: str, payload: dict[str, Any]) -> None:
        from azure.storage.blob import ContentSettings

        self.container.get_blob_client(name).upload_blob(
            json.dumps(payload, default=str).encode("utf-8"),
            overwrite=True,
            content_settings=ContentSettings(content_type="application/json"),
        )

    def upload_file(self, name: str, path: Path, content_type: str) -> None:
        from azure.storage.blob import ContentSettings

        with path.open("rb") as fh:
            self.container.get_blob_client(name).upload_blob(
                fh, overwrite=True, content_settings=ContentSettings(content_type=content_type)
            )

    # --- queue -------------------------------------------------------------
    def receive(self):
        return self.queue.receive_message(visibility_timeout=self.settings.visibility_timeout_seconds)

    def delete(self, message) -> None:
        self.queue.delete_message(message)

    def retry_later(self, message) -> None:
        self.queue.update_message(message, visibility_timeout=self.settings.retry_delay_seconds)

    def to_poison(self, message) -> None:
        try:
            self.poison.create_queue()
        except ResourceExistsError:
            pass
        except HttpResponseError:
            pass  # in Azure the queue comes from Terraform; data roles cannot create it
        self.poison.send_message(message.content)
        self.queue.delete_message(message)
