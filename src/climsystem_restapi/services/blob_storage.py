from __future__ import annotations

import base64
from dataclasses import dataclass

from azure.core.exceptions import ResourceNotFoundError
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient

from climsystem_restapi.core.config import settings


@dataclass(slots=True)
class BlobReadResult:
    blob_name: str
    content: str
    encoding: str
    content_type: str | None
    size: int


class BlobStorageService:
    def __init__(
        self,
        account_url: str,
        container_name: str,
    ) -> None:
        self._account_url = account_url
        self._container_name = container_name

    def read_blob(self, blob_name: str) -> BlobReadResult:
        if not self._account_url:
            raise ValueError("Azure Storage account URL is not configured")

        client = BlobServiceClient(
            account_url=self._account_url,
            credential=ManagedIdentityCredential(),
        )
        blob_client = client.get_blob_client(
            container=self._container_name,
            blob=blob_name,
        )

        try:
            downloader = blob_client.download_blob()
            data = downloader.readall()
            properties = blob_client.get_blob_properties()
        except ResourceNotFoundError:
            raise

        content_type = None
        if properties.content_settings is not None:
            content_type = properties.content_settings.content_type

        try:
            content = data.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            content = base64.b64encode(data).decode("ascii")
            encoding = "base64"

        return BlobReadResult(
            blob_name=blob_name,
            content=content,
            encoding=encoding,
            content_type=content_type,
            size=len(data),
        )

    def list_blobs(self, prefix: str | None = None) -> list[str]:
        if not self._account_url:
            raise ValueError("Azure Storage account URL is not configured")

        client = BlobServiceClient(
            account_url=self._account_url,
            credential=ManagedIdentityCredential(),
        )
        container_client = client.get_container_client(self._container_name)
        names: list[str] = []
        for blob in container_client.list_blobs(name_starts_with=prefix):
            names.append(blob.name)
        return names


def get_blob_storage_service() -> BlobStorageService:
    return BlobStorageService(
        account_url=settings.azure_storage_account_url,
        container_name=settings.azure_storage_container_name,
    )