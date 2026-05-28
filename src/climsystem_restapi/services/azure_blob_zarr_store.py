from __future__ import annotations

from azure.core.exceptions import ResourceNotFoundError
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient
from zarr.abc.store import ByteRequest, OffsetByteRequest, RangeByteRequest, Store, SuffixByteRequest
from zarr.core.buffer import BufferPrototype


class AzureBlobZarrStore(Store):
    def __init__(self, account_url: str, container_name: str, prefix: str) -> None:
        super().__init__(read_only=True)
        self._container_client = BlobServiceClient(
            account_url=account_url,
            credential=ManagedIdentityCredential(),
        ).get_container_client(container_name)
        self._prefix = prefix.strip("/")
        self._keys: list[str] | None = None

    def _blob_name(self, key: str) -> str:
        if not self._prefix:
            return key.lstrip("/")
        return f"{self._prefix}/{key.lstrip('/')}"

    def _relative_blob_name(self, blob_name: str) -> str:
        if not self._prefix:
            return blob_name.lstrip("/")
        if blob_name == self._prefix:
            return ""
        if blob_name.startswith(f"{self._prefix}/"):
            return blob_name[len(self._prefix) + 1 :]
        return blob_name

    def _load_keys(self) -> list[str]:
        if self._keys is None:
            prefix = f"{self._prefix}/" if self._prefix else ""
            self._keys = [self._relative_blob_name(blob.name) for blob in self._container_client.list_blobs(name_starts_with=prefix)]
        return self._keys

    def __eq__(self, value: object) -> bool:
        return (
            isinstance(value, AzureBlobZarrStore)
            and self._container_client.container_name == value._container_client.container_name
            and self._prefix == value._prefix
        )

    def _download_blob_bytes(self, key: str, byte_range: ByteRequest | None = None) -> bytes:
        blob_client = self._container_client.get_blob_client(self._blob_name(key))
        download_kwargs: dict[str, int] = {}

        if isinstance(byte_range, RangeByteRequest):
            download_kwargs["offset"] = byte_range.start
            download_kwargs["length"] = byte_range.end - byte_range.start
        elif isinstance(byte_range, OffsetByteRequest):
            download_kwargs["offset"] = byte_range.offset
        elif isinstance(byte_range, SuffixByteRequest):
            size = blob_client.get_blob_properties().size
            download_kwargs["offset"] = max(size - byte_range.suffix, 0)

        try:
            return blob_client.download_blob(**download_kwargs).readall()
        except ResourceNotFoundError as exc:
            raise FileNotFoundError(key) from exc

    async def get(self, key: str, prototype: BufferPrototype, byte_range: ByteRequest | None = None):
        try:
            data = self._download_blob_bytes(key, byte_range)
        except FileNotFoundError:
            return None
        return prototype.buffer.from_bytes(data)

    async def get_partial_values(self, prototype: BufferPrototype, key_ranges):
        values = []
        for key, byte_range in key_ranges:
            values.append(await self.get(key, prototype, byte_range))
        return values

    async def exists(self, key: str) -> bool:
        try:
            return self._container_client.get_blob_client(self._blob_name(key)).exists()
        except Exception:
            return False

    async def list(self):
        async for key in self.list_prefix(""):
            yield key

    async def list_prefix(self, prefix: str):
        if prefix and not prefix.endswith("/"):
            prefix = f"{prefix}/"
        combined_prefix = f"{self._prefix}/{prefix}" if self._prefix else prefix
        for blob in self._container_client.list_blobs(name_starts_with=combined_prefix):
            yield self._relative_blob_name(blob.name)

    async def list_dir(self, prefix: str):
        if prefix and not prefix.endswith("/"):
            prefix = f"{prefix}/"
        combined_prefix = f"{self._prefix}/{prefix}" if self._prefix else prefix
        seen: set[str] = set()
        for blob in self._container_client.list_blobs(name_starts_with=combined_prefix):
            relative = self._relative_blob_name(blob.name)
            if prefix:
                relative = relative[len(prefix) :] if relative.startswith(prefix) else relative
            head = relative.split("/", 1)[0]
            if head and head not in seen:
                seen.add(head)
                yield f"{prefix}{head}" if prefix else head

    @property
    def supports_listing(self) -> bool:
        return True

    @property
    def supports_writes(self) -> bool:
        return False

    @property
    def supports_deletes(self) -> bool:
        return False

    async def set(self, key: str, value):
        raise NotImplementedError("AzureBlobZarrStore is read-only")

    async def delete(self, key: str):
        raise NotImplementedError("AzureBlobZarrStore is read-only")