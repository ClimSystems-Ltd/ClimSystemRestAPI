from dataclasses import asdict
import os
import shutil
import tempfile
import zipfile
from typing import Optional

import numpy as np
import xarray as xr
from azure.storage.blob import BlobServiceClient
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import ManagedIdentityCredential

from fastapi import APIRouter, Depends, HTTPException, status, Query

from climsystem_restapi.schemas.blob import BlobReadResponse, BlobReadRequest
from climsystem_restapi.core.config import settings
from climsystem_restapi.services.blob_storage import (
    BlobStorageService,
    get_blob_storage_service,
)

router = APIRouter()


def _find_zarr_root(extract_dir: str) -> str:
    """Return the directory that contains the Zarr group metadata."""
    for root, _, files in os.walk(extract_dir):
        if "zarr.json" in files or ".zgroup" in files or ".zmetadata" in files:
            return root
    return extract_dir


def _open_zarr_dataset(zarr_root: str) -> xr.Dataset:
    """Open a Zarr v3 dataset first, then fall back to xarray defaults."""
    try:
        return xr.open_zarr(zarr_root, zarr_version=3)
    except TypeError:
        # Older xarray versions may not accept zarr_version.
        return xr.open_zarr(zarr_root)
    except Exception:
        # If the store is actually v2 or the explicit v3 hint fails, try default.
        return xr.open_zarr(zarr_root)


def _summarize_dataset(ds: xr.Dataset) -> dict:
    coordinates = {
        "latitude": {
            "min": float(ds.latitude.min()),
            "max": float(ds.latitude.max()),
        },
        "longitude": {
            "min": float(ds.longitude.min()),
            "max": float(ds.longitude.max()),
        },
        "time": {
            "start": str(ds.time[0].item()),
            "end": str(ds.time[-1].item()),
        }
        if "time" in ds.dims
        else None,
    }

    return {
        "variables": list(ds.data_vars),
        "dimensions": {dim: len(ds[dim]) for dim in ds.dims},
        "coordinates": coordinates,
        "attributes": ds.attrs,
    }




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



def _get_data(
    container: str,
    zarr_path: str,
    lat: float = Query(..., description="Latitude"),
    lon: float = Query(..., description="Longitude"),
    variables: Optional[str] = Query(None, description="List of variables to query (comma-separated)"),
    time: Optional[str] = Query(None, description="Time (YYYY-MM-DD)"),
):
    result = None
    try:
        # Download blob to temp file
        service = BlobServiceClient(
            account_url=settings.azure_storage_account_url,
            credential=ManagedIdentityCredential(),
        )
        blob_client = service.get_blob_client(container=container, blob=zarr_path)

        try:
            stream = blob_client.download_blob()
            data = stream.readall()
        except ResourceNotFoundError:
            raise HTTPException(status_code=404, detail=f"Blob '{zarr_path}' not found in container '{container}'")

        tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        try:
            tmp.write(data)
            tmp.flush()
            tmp.close()

            extract_dir = tempfile.mkdtemp(prefix="zarr_extract_")
            try:
                with zipfile.ZipFile(tmp.name, "r") as archive:
                    archive.extractall(extract_dir)

                zarr_root = _find_zarr_root(extract_dir)
                ds = _open_zarr_dataset(zarr_root)
                result = _summarize_dataset(ds)
            finally:
                shutil.rmtree(extract_dir, ignore_errors=True)
        finally:
            try:
                os.remove(tmp.name)
            except Exception:
                pass

        return result

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _read_fixed_zarr_blob(blob_name: str) -> dict:
    """Read a fixed Zarr zip blob from the configured default container and return a dataset summary."""
    return _get_data(settings.azure_storage_container_name, blob_name)



@router.post(
    "/data/read",
    summary="Read point data from a zipped Zarr (blob name provided in request body)",
)
def data_read(
    request: BlobReadRequest,
):
    # Use container from settings and blob name from request body
    container = settings.azure_storage_container_name
    zarr_path = request.blob_name
    return _get_data(container, zarr_path)


@router.get(
    "/data/read",
    summary="Read summary data from specific Zarr blob (blob name provided as query parameter for testing)",
)
def data_read_newzealand_heatwave_days(request: BlobReadRequest) -> dict:
    container = settings.azure_storage_container_name
    zarr_path = request.blob_name
    return _read_fixed_zarr_blob(zarr_path)


@router.post(
    "/read",
    summary="Read a blob file by name provided in the request body",
    response_model=BlobReadResponse,
)
def read_blob(
    request: BlobReadRequest,
    blob_service: BlobStorageService = Depends(get_blob_storage_service),
) -> BlobReadResponse:
    blob_name = request.blob_name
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