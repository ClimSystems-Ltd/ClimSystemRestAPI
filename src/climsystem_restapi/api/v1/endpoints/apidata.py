from dataclasses import asdict
import gc
import glob
import os

from azure.core.exceptions import ResourceNotFoundError
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi.responses import PlainTextResponse

import numpy as np
import xarray as xr

from climsystem_restapi.schemas.blob import BlobReadResponse, RegionDataRequest
from climsystem_restapi.services.blob_storage import (
    BlobStorageService,
    get_blob_storage_service,
)
from climsystem_restapi.services.zarr_dataset import (
    ZarrDatasetService,
    get_zarr_dataset_service,
)

router = APIRouter()

API_VERSION = "v1"
GLOBAL_PARAS = {API_VERSION: {"PATH_REGION_DATA": ""}}
COASTLINE = None
LANDLINE = None
smart_sel = None


class ZipStringToBytes:
    def __init__(self, content: str) -> None:
        self._content = content

    def zip(self) -> bytes:
        return self._content.encode("utf-8")


def get_climate_region_data_service() -> ZarrDatasetService:
    return get_zarr_dataset_service()


def _normalize_region_args(args: dict) -> dict:
    args["year"] = sorted(args["year"])
    args["month"] = sorted(args["month"])
    args["cat"] = sorted(args["cat"])
    args["hrs"] = sorted(args["hrs"])
    args["ari"] = sorted(args["ari"])
    args["ssp"] = sorted(args["ssp"])
    args["pth"] = sorted(args["pth"])
    args["depth"] = sorted(args["depth"])
    args["variable"] = sorted(args["variable"])
    args["lon"] = [(lon + 180) % 360 - 180 for lon in args["lon"]]
    args["kind"] = [kind.lower() for kind in args["kind"]]
    args["nscore"] = args["nscore"] if args["nscore"] in [5, 10] else 10
    args["format"] = args["format"] if args["format"].lower() in ["json", "dataset"] else "json"
    args["compress"] = args["compress"] if args["compress"].lower() in ["yes", "no"] else "no"
    args["blob_name"] = args["blob_name"] if args["blob_name"] else f"{args['region']}_data.zarr"
    return args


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


@router.post(
    "/data/read",
    summary="Read region-style data request and optionally return a zipped Zarr summary",
)
async def data_read(
    request: RegionDataRequest,
    zarr_service: ZarrDatasetService = Depends(get_zarr_dataset_service),
) -> dict:
    args = _normalize_region_args(request.model_dump())
    region = args["region"]
    zarr_path = args["zarr_path"]

    if len(args["kind"]) == 0 or any(kind not in ["data", "change", "score"] for kind in args["kind"]):
        return JSONResponse(
            status_code=400,
            content={"INFO": 'The request parameter "kind" is incorrent, choose at least one of [ data, change, score ]'},
        )

    results = [], [], {}, {}, {}



    if args["lat"] and args["lon"] and args["year"]:
        if len(args["lat"]) != len(args["lon"]):
            return JSONResponse(status_code=400, content={"INFO": 'Argument "lat" and "lon" must be same length.'})
        results = await zarr_service.get_data_v3(
            zarr_path,
            API_VERSION,
            args,
            GLOBAL_PARAS=GLOBAL_PARAS,
            COASTLINE=COASTLINE,
            LANDLINE=LANDLINE,
            smart_sel=smart_sel,
        )
    else:
        results = await zarr_service.get_info_v3(zarr_path, API_VERSION, args["cat"], GLOBAL_PARAS=GLOBAL_PARAS)

    results["Request_Body"] = args
    results["Request_Body"]["key"] = "*****"
    results["Request_Body"]["point"] = list(zip(args["lat"], args["lon"]))
    results["Request_Body"]["change_from_year"] = args["year"][0]
    results["Point_Data_Source"] = f"Region_Database: {region}"

    return PlainTextResponse(content=ZipStringToBytes(str(results)).zip()) if args["compress"] == "yes" else JSONResponse(content=results)

