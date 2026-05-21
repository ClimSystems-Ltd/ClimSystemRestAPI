from dataclasses import asdict

from azure.core.exceptions import ResourceNotFoundError
from fastapi import APIRouter, Depends, HTTPException, status

from climsystem_restapi.schemas.blob import BlobReadResponse
from climsystem_restapi.services.blob_storage import (
    BlobStorageService,
    get_blob_storage_service,
)

router = APIRouter()


@router.get(
    "/{blob_name:path}",
    summary="Read a blob file",
    response_model=BlobReadResponse,
)
def read_blob(
    blob_name: str,
    blob_service: BlobStorageService = Depends(get_blob_storage_service),
) -> BlobReadResponse:
    try:
        result = blob_service.read_blob(blob_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except ResourceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Blob '{blob_name}' was not found",
        ) from exc

    return BlobReadResponse(**asdict(result))


@router.get(
    "/debug/list",
    summary="List blobs in configured container",
)
def list_blobs(
    prefix: str | None = None,
    blob_service: BlobStorageService = Depends(get_blob_storage_service),
) -> list[str]:
    try:
        names = blob_service.list_blobs(prefix=prefix)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return names