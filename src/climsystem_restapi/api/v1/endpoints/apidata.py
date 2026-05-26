from __future__ import annotations

from dataclasses import asdict
import gc
import glob
import os
import traceback
import logging
from typing import Optional, List, Set
from azure.core.exceptions import ResourceNotFoundError
from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, EmailStr
import numpy as np
from fastapi import FastAPI, Query
from sqlalchemy import true
import xarray as xr
import geopandas as gpd
import os, sys; sys.path.append(os.path.join('.', '.apps')) 
from ....middleware.cors import CORSMiddleware
from climsystem_restapi.schemas.blob import BlobReadResponse, RegionDataRequest
from climsystem_restapi.services.blob_storage import (
    BlobStorageService,
    get_blob_storage_service,
)
from climsystem_restapi.services.zarr_dataset import (
    ZarrDatasetService,
    get_zarr_dataset_service,
)
from ....utils.process import (
    xPreprocess,
    dims_copy,
    fillna,
    shape2coords,
    smart_sel,
)

router = APIRouter()

logger = logging.getLogger(__name__)

class Path:
    # Author: Zhaoquan YU - Johnny
    # Last Modify: 03/03/2024
    # Auto format path on OS
    def __init__(self, string):
        self.string = string
        self.sep = '/'
        
    def format(self):
        import os
        if self.sep in self.string and self.sep!=os.sep:
            self.string = self.string.replace(self.sep, os.sep)
        return self.string

API_VERSION = "v3"
class GlobalParas:
    def __init__(self, path:str="v3/API_Parameter/GLOBAL_PARAS.json"):
        self.path = path
        self.data = None
        
    def read(self):
        import os, numpy as np
        nan = np.nan
        try:
            with open(self.path, 'r') as f:
                self.data = eval(f.read())
        except Exception:
            # on any error, leave self.data as None
            self.data = None
        return self.data


class VersionedParasDict(dict):
    def _looks_like_flat_config(self) -> bool:
        return any(
            key in self
            for key in (
                "PATH_PARA",
                "PATH_REGION_DATA",
                "PATH_GLOBAL_DATA",
                "breaks",
                "centers",
                "AR6_curves",
                "AR5_curves",
            )
        )

    def __getitem__(self, key):
        if dict.__contains__(self, key):
            value = dict.__getitem__(self, key)
            if isinstance(value, dict):
                return value

        if self._looks_like_flat_config():
            return self

        if "v3" in self:
            value = dict.__getitem__(self, "v3")
            if isinstance(value, dict):
                return value

        for value in self.values():
            if isinstance(value, dict):
                return value

        return {}

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,)

def _load_countries_shp() -> object | None:
    candidates = []
    if len(sys.argv) > 1 and sys.argv[1] == 'COUNTRIES_SHP_adj':
        candidates.append(Path(f'{API_VERSION}/API_Parameter/gadm1_countries_adj.dbf').format())
    candidates.append(Path(f'{API_VERSION}/API_Parameter/countries.dbf').format())

    for path in candidates:
        try:
            return gpd.read_file(path, encoding='utf-8')
        except Exception:
            continue

    return None

try:
    from fastapi_cprofile.profiler import CProfileMiddleware
except ImportError:
    CProfileMiddleware = None

try:
    if len(sys.argv) > 1 and sys.argv[1] == 'cProfile' and CProfileMiddleware is not None:
        app.add_middleware(CProfileMiddleware)
except:
    pass

COUNTRIES_SHP = _load_countries_shp()

def _load_global_paras() -> dict:
    data = GlobalParas(path=Path(f"{API_VERSION}/API_Parameter/GLOBAL_PARAS.json").format()).read()
    return data if isinstance(data, dict) else {}


GLOBAL_PARAS = VersionedParasDict(_load_global_paras())
GLOBAL_PARAS_V3 = GLOBAL_PARAS[API_VERSION] if GLOBAL_PARAS else {}

try:
    coastline_path = os.path.join(GLOBAL_PARAS_V3.get('PATH_PARA', ''), 'ne_10m_coastline.shp')
    COASTLINE = shape2coords(coastline_path) if GLOBAL_PARAS_V3.get('PATH_PARA') and os.path.exists(coastline_path) else None
except Exception:
    COASTLINE = None

try:
    landline_path = os.path.join(GLOBAL_PARAS_V3.get('PATH_PARA', ''), 'global_landline_coords.npy')
    LANDLINE = np.load(landline_path) if GLOBAL_PARAS_V3.get('PATH_PARA') and os.path.exists(landline_path) else None
except Exception:
    LANDLINE = None

API_KEYS = GLOBAL_PARAS_V3.get('API_KEYS', [])
GOOGLE_MAPS_KEY = GLOBAL_PARAS_V3.get('GOOGLE_MAPS_KEY', '')
ACTIVE = GLOBAL_PARAS_V3.get('ACTIVE', '')



class ZipStringToBytes:
    def __init__(self, content: str) -> None:
        self._content = content

    def zip(self) -> bytes:
        return self._content.encode("utf-8")


def get_climate_region_data_service() -> ZarrDatasetService:
    return get_zarr_dataset_service()


# Module-level Zarr service instance so endpoints can use it without Depends
zarr_service: ZarrDatasetService = get_zarr_dataset_service()


def _ensure_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, set):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _normalize_region_args(args: dict) -> dict:
    args["year"] = sorted(_ensure_list(args["year"]))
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
async def data_read(request: RegionDataRequest) -> dict:
    logger.warning(f"data_read entry: raw_request={request.model_dump()}")
    args = _normalize_region_args(request.model_dump())
    region = args["region"]
    zarr_path = args.get("zarr_path") or []
    if not zarr_path and args.get("blob_name"):
        zarr_path = [args["blob_name"]]
    elif isinstance(zarr_path, str):
        zarr_path = [zarr_path]

    if not zarr_path:
        return JSONResponse(
            status_code=400,
            content={"INFO": 'The request must include either "zarr_path" or "blob_name".'},
        )

    args["zarr_path"] = zarr_path

    if len(args["kind"]) == 0 or any(kind not in ["data", "change", "score"] for kind in args["kind"]):
        return JSONResponse(
            status_code=400,
            content={"INFO": 'The request parameter "kind" is incorrent, choose at least one of [ data, change, score ]'},
        )

    results = [], [], {}, {}, {}



    if args["lat"] and args["lon"] and args["year"]:
        if len(args["lat"]) != len(args["lon"]):
            return JSONResponse(status_code=400, content={"INFO": 'Argument "lat" and "lon" must be same length.'})
        try:
            logger.warning(f"get_data_v3 request: zarr_path={zarr_path} lat={args['lat']} lon={args['lon']} year={args['year']} kind={args['kind']}")
            results = await zarr_service.get_data_v3(
                zarr_path,
                API_VERSION,
                args,
                GLOBAL_PARAS=GLOBAL_PARAS,
                COASTLINE=COASTLINE,
                LANDLINE=LANDLINE,
                smart_sel=smart_sel,
            )
        except Exception as e:
            return JSONResponse(status_code=500, content={"INFO": str(e), "traceback": traceback.format_exc()})
    else:
        results = await zarr_service.get_info_v3(zarr_path, API_VERSION, args["cat"], GLOBAL_PARAS=GLOBAL_PARAS)

    results["Request_Body"] = args
    results["Request_Body"]["key"] = "*****"
    results["Request_Body"]["point"] = list(zip(args["lat"], args["lon"]))
    results["Request_Body"]["change_from_year"] = args["year"][0]
    results["Point_Data_Source"] = f"Region_Database: {region}"

    return PlainTextResponse(content=ZipStringToBytes(str(results)).zip()) if args["compress"] == "yes" else JSONResponse(content=results)


@router.post('/api/v3/region/{region}/', status_code=200)
async def api_region_data_v3(region:Optional[str], args:Item):

    args = args.model_dump()
    if true:

        args['year'] = sorted(args['year'])
        args['month'] = sorted(args['month'])
        args['year'] = sorted(args['year'])
        args['cat'] = sorted(args['cat'])
        args['hrs'] = sorted(args['hrs'])
        args['ari'] = sorted(args['ari'])
        args['ssp'] = sorted(args['ssp'])
        args['pth'] = sorted(args['pth'])
        args['depth'] = sorted(args['depth'])
        args['variable'] = sorted(args['variable'])
        args['lon'] = [(lon+180)%360-180 for lon in args['lon']]
        args['kind'] = [kind.lower() for kind in args['kind']]
        args['nscore'] = args['nscore'] if args['nscore'] in [5,10] else 10
        args['format'] = args['format'] if args['format'].lower() in ["json","dataset"] else "json"
        args['compress'] = args['compress'] if args['compress'].lower() in ["yes", "no"] else "no"

        if len(args['kind'])==0 or any([kind not in ["data","change","score"] for kind in args['kind']]):
            return JSONResponse(status_code=400, content={'INFO': 'The request parameter "kind" is incorrent, choose at least one of [ data, change, score ]'})

        vns, _fns_, units, regions, results = [], [], {}, {}, {}

        if args['variable']:
            for vn in args['variable']:
                _fns_ += sorted(glob.glob(os.path.join(GLOBAL_PARAS[API_VERSION]['PATH_REGION_DATA'], vn, '*.nc4')))
        else:
            for vn in sorted(glob.glob(os.path.join(GLOBAL_PARAS[API_VERSION]['PATH_REGION_DATA'], '*'))):
                fns = glob.glob(os.path.join(vn, '*.nc4'))
                _fns_ += fns

        for fn in _fns_:
            ds = xr.open_dataset(fn)
            vn = list(ds.data_vars.keys())[0]
            vns.append(vn)
            units[vn] = ds[vn].units if 'units' in ds[vn].attrs else ''
            region_key = fn.split(os.sep)[-1].split('_')[0]

            left    = np.floor(ds.lon.min().values)
            right   = np.ceil(ds.lon.max().values)
            bottom  = np.floor(ds.lat.min().values)
            top     = np.ceil(ds.lat.max().values)
            value   = {'lat' : [ str(bottom), str(top) ], 'lon' : [ str(left), str(right) ]}

            if vn in regions:
                regions[vn].update({region_key : value})
            else:
                regions[vn] = {region_key : value}

            ds.close; del ds; gc.collect()

        if region not in ['*']:
            fns = [fn for fn in _fns_ if region in fn]
            if fns:
                if args['lat'] and args['lon'] and args['year']:
                    if len(args['lat'])!=len(args['lon']): return JSONResponse(status_code=400, content={'INFO': 'Argument "lat" and "lon" must be same length.'})
                    try:
                        logger.warning(f"get_data_v3 request (region): fns={fns} lat={args['lat']} lon={args['lon']} year={args['year']} kind={args['kind']}")
                        results = await zarr_service.get_data_v3(fns, API_VERSION, args, GLOBAL_PARAS=GLOBAL_PARAS, COASTLINE=COASTLINE, LANDLINE=LANDLINE, smart_sel=smart_sel)
                    except Exception as e:
                        return JSONResponse(status_code=500, content={"INFO": str(e), "traceback": traceback.format_exc()})
                else:
                    results = await zarr_service.get_info_v3(fns, API_VERSION, args['cat'], GLOBAL_PARAS=GLOBAL_PARAS)

                results['Request_Body'] = args
                results['Request_Body']['key'] = '*****'
                results['Request_Body']['point'] = list(zip(args['lat'], args['lon']))
                results['Request_Body']['change_from_year'] = args['year'][0]
                results['Point_Data_Source'] = f'Region_Database: {region}'

                return PlainTextResponse(content=ZipStringToBytes(str(results)).zip()) if args['compress']=="yes" else JSONResponse(content=results)

        results = {'variable': sorted(set(vns)), 'units': units, 'region': regions}

        return PlainTextResponse(content=ZipStringToBytes(str(results)).zip()) if args['compress']=="yes" else JSONResponse(content=results)

    return JSONResponse(status_code=401, content={
        'INFO': 'You must use an API key to authenticate each request to GCD API and count is not less 0. For additional information, please refer to "www.climsystems.com"'
        })


class Item(BaseModel):
    key: Optional[str]
    email: Optional[EmailStr]
    format: Optional[str] = 'json' or 'dataset'
    compress: Optional[str] =  'no' or 'yes'
    nscore: Optional[int] = 10 or 5
    kind: Optional[Set[str]] = Query(['data','change','score'])
    year: Optional[int | Set[int]] = Query([2005,2030,2050,2070,2090])
    month: Optional[Set[int]] = Query([1,2,3,4,5,6,7,8,9,10,11,12])
    lat: Optional[List[float]] = []
    lon: Optional[List[float]] = []
    variable: Optional[Set[str]] = []
    cat: Optional[Set[str]] = []
    hrs: Optional[Set[int]] = Query([24])
    ari: Optional[Set[int]] = Query([100])
    ssp: Optional[Set[int]] = Query([245,585])
    pth: Optional[Set[float]] = Query([5.,50.,95.])
    depth: Optional[Set[float]] = Query([0.])
    define_baseline: Optional[dict] = {}