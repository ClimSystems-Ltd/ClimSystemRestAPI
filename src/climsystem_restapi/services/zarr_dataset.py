from __future__ import annotations

import datetime
import glob
import os
import traceback
import shutil
import tempfile
import zipfile
import io
import uuid
from contextlib import nullcontext
from contextlib import contextmanager
from typing import Any

import numpy as np
import xarray as xr
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient
from xarray.tutorial import version
import logging
try:
    import rasterio as rio
except Exception:
    rio = None

from climsystem_restapi.core.config import settings
from ..utils.gets import get_curve, get_distance_coast, get_value_from_NSEW_tile
from ..utils.methods import cluster_centers, cluster_breaks

logger = logging.getLogger(__name__)


class ZarrDatasetService:
    def __init__(self, account_url: str, container_name: str) -> None:
        self._account_url = account_url
        self._container_name = container_name

    def read_summary(self, blob_name: str) -> dict:
        data = self._download_blob(blob_name)
        tmp_zip_path = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        try:
            tmp_zip_path.write(data)
            tmp_zip_path.flush()
            tmp_zip_path.close()

            extract_dir = tempfile.mkdtemp(prefix="zarr_extract_")
            try:
                with zipfile.ZipFile(tmp_zip_path.name, "r") as archive:
                    archive.extractall(extract_dir)

                zarr_root = self._find_zarr_root(extract_dir)
                dataset = self._open_zarr_dataset(zarr_root)
                return self._summarize_dataset(dataset)
            finally:
                shutil.rmtree(extract_dir, ignore_errors=True)
        finally:
            try:
                os.remove(tmp_zip_path.name)
            except Exception:
                pass

    def _download_blob(self, blob_name: str) -> bytes:
        service = BlobServiceClient(
            account_url=self._account_url,
            credential=ManagedIdentityCredential(),
        )
        blob_client = service.get_blob_client(
            container=self._container_name,
            blob=blob_name,
        )

        try:
            stream = blob_client.download_blob()
            return stream.readall()
        except ResourceNotFoundError as exc:
            raise ResourceNotFoundError(
                message=f"Blob '{blob_name}' not found in container '{self._container_name}'"
            ) from exc

    def _find_zarr_root(self, extract_dir: str) -> str:
        for root, _, files in os.walk(extract_dir):
            if "zarr.json" in files or ".zgroup" in files or ".zmetadata" in files:
                return root
        return extract_dir

    def _open_zarr_dataset(self, zarr_root: str) -> xr.Dataset:
        logger.warning(f"_open_zarr_dataset: opening zarr_root={zarr_root}")
        try:
            return xr.open_zarr(zarr_root, zarr_version=3)
        except TypeError:
            return xr.open_zarr(zarr_root)
        except Exception:
            return xr.open_zarr(zarr_root)

    def _summarize_dataset(self, dataset: xr.Dataset) -> dict:
        coordinates = {
            "latitude": {
                "min": float(dataset.latitude.min()),
                "max": float(dataset.latitude.max()),
            },
            "longitude": {
                "min": float(dataset.longitude.min()),
                "max": float(dataset.longitude.max()),
            },
            "time": {
                "start": str(dataset.time[0].item()),
                "end": str(dataset.time[-1].item()),
            }
            if "time" in dataset.dims
            else None,
        }

        return {
            "variables": list(dataset.data_vars),
            "dimensions": {dim: len(dataset[dim]) for dim in dataset.dims},
            "coordinates": coordinates,
            "attributes": dataset.attrs,
        }


    def read_dataset(self, blob_name: str) -> xr.Dataset:
        """Download a blob (expected to be a zipped Zarr store), extract it,
        open the Zarr store as an xarray.Dataset, load it into memory, and
        return the loaded Dataset. Temporary files are removed before return.

        Raises ResourceNotFoundError if the blob is not found.
        Raises ValueError if the blob content is not a zip archive containing a Zarr store.
        """
        data = self._download_blob(blob_name)
        logger.warning(f"read_dataset: downloaded blob_name={blob_name}, bytes={len(data)}")

        buf = io.BytesIO(data)
        if not zipfile.is_zipfile(buf):
            raise ValueError("Blob content is not a zip archive containing a Zarr store")

        tmp_zip_path = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        try:
            tmp_zip_path.write(data)
            tmp_zip_path.flush()
            tmp_zip_path.close()

            extract_dir = tempfile.mkdtemp(prefix="zarr_extract_")
            try:
                with zipfile.ZipFile(tmp_zip_path.name, "r") as archive:
                    archive.extractall(extract_dir)
                logger.warning(f"read_dataset: extracted blob_name={blob_name} to extract_dir={extract_dir}")

                zarr_root = self._find_zarr_root(extract_dir)
                logger.warning(f"read_dataset: resolved zarr_root={zarr_root}")
                dataset = self._open_zarr_dataset(zarr_root)
                # load into memory so we can safely remove the extracted files
                logger.warning(f"read_dataset: loading dataset blob_name={blob_name}")
                dataset = dataset.load()
                logger.warning(f"read_dataset: loaded dataset blob_name={blob_name}")
                return dataset
            finally:
                shutil.rmtree(extract_dir, ignore_errors=True)
        finally:
            try:
                os.remove(tmp_zip_path.name)
            except Exception:
                pass

    @contextmanager
    def read_dataset_context(self, blob_name: str):
        """Open a zipped Zarr store lazily and keep backing files alive for the caller.

        The dataset is not loaded into memory. Temporary files are removed when
        the caller exits the context.
        """
        data = self._download_blob(blob_name)
        logger.warning(f"read_dataset_context: downloaded blob_name={blob_name}, bytes={len(data)}")

        buf = io.BytesIO(data)
        if not zipfile.is_zipfile(buf):
            raise ValueError("Blob content is not a zip archive containing a Zarr store")

        tmp_zip_path = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        extract_dir = tempfile.mkdtemp(prefix="zarr_extract_")
        try:
            tmp_zip_path.write(data)
            tmp_zip_path.flush()
            tmp_zip_path.close()

            with zipfile.ZipFile(tmp_zip_path.name, "r") as archive:
                archive.extractall(extract_dir)
            logger.warning(f"read_dataset_context: extracted blob_name={blob_name} to extract_dir={extract_dir}")

            zarr_root = self._find_zarr_root(extract_dir)
            logger.warning(f"read_dataset_context: resolved zarr_root={zarr_root}")
            dataset = self._open_zarr_dataset(zarr_root)
            logger.warning(f"read_dataset_context: opened dataset blob_name={blob_name}")
            yield dataset
        finally:
            shutil.rmtree(extract_dir, ignore_errors=True)
            try:
                os.remove(tmp_zip_path.name)
            except Exception:
                pass

    async def get_info_v3(self, fns, version, cat, GLOBAL_PARAS=None):
            vns, units, results, resolution, source, coverage = [], {}, {}, {}, {}, {}
            version_paras = GLOBAL_PARAS[version] if GLOBAL_PARAS else {}
            logger.warning(f"get_info_v3: fns={fns} version={version} PATH_PARA={version_paras.get('PATH_PARA')}")
            path_para = version_paras.get('PATH_PARA')
            for fn in fns:
                dataset_context = self.read_dataset_context(fn) if fn.endswith(".zarr.zip") else xr.open_dataset(fn)
                with dataset_context as ds:
                    vn = list(ds.data_vars.keys())[0]
                    if not (cat==['__no__'] and 'cat' in ds.coords):
                        vns.append(vn)
                        units[vn] = ds[vn].units if 'units' in ds[vn].attrs else ds.units if 'units' in ds.attrs else ''
                        source[vn] = ds[vn].source if 'source' in ds[vn].attrs else ds.source if 'source' in ds.attrs else ''
                        coverage[vn] = ds[vn].coverage if 'coverage' in ds[vn].attrs else ds.coverage if 'coverage' in ds.attrs else ''
                        resolution[vn] = str(abs(np.diff(ds.lat[0:2]).round(6)[0]))

                        for k in ds.coords:
                            if k not in results:
                                results[k] = ds.coords[k].values.tolist()
                            else:
                                results[k] = np.union1d( results[k], ds.coords[k].values.tolist() ).tolist() # Find the union of two arrays.
                                #results[k] = np.intersect1d( results[k], ds.coords[k].values.tolist() ).tolist() # Find the intersection of two arrays.

                        ptn_fn = []
                        if path_para:
                            ptn_fn = (
                                    glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) +
                                    glob.glob(os.path.join(path_para, 'Change*%s*'   % vn, '*.nc4'))
                                    )
                        if ptn_fn:
                            with xr.open_mfdataset(ptn_fn, combine='by_coords') as ds:
                                for k in ds.coords:
                                    if k not in results:
                                        results[k] = ds.coords[k].values.tolist()
                                    else:
                                        results[k] = np.union1d( results[k], ds.coords[k].values.tolist() ).tolist() # Find the union of two arrays.
                                        #results[k] = np.intersect1d( results[k], ds.coords[k].values.tolist() ).tolist() # Find the intersection of two arrays.

            results['variable'] = vns
            results['units'] = units
            results['source'] = source
            results['coverage'] = coverage
            results['resolution'] = resolution

            # get SSP from gmdt
            if 'ssp' not in results:
                results['ssp'] = np.intersect1d( list(get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS).keys()), list(get_curve('SLR', version, GLOBAL_PARAS=GLOBAL_PARAS).keys()) ).tolist()
            # get Year from gmdt
            if 'year' not in results:
                k = results['ssp'][0]
                results['year'] = np.intersect1d( list(get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS)[k].keys()), list(get_curve('SLR', version, GLOBAL_PARAS=GLOBAL_PARAS)[k].keys()) ).tolist()
            # get latlng range
            for k in results:
                if k in ['lat','lon'] and results[k]:
                        results[k] = [ np.floor(min(results[k])), np.ceil(max(results[k])) ]

            return dict(sorted([(k,v) for k,v in results.items() if v], reverse=True))

    async def get_data_v3(
        self,
        fns,
        version,
        opt_crs,
        fillnan_fns=None,
        coverages=("land", "ocean", "global", "coast", ""),
        GLOBAL_PARAS=None,
        COASTLINE=None,
        LANDLINE=None,
        smart_sel=None,
    ):
        # Safely retrieve breaks/centers and path settings from GLOBAL_PARAS; avoid KeyError when config missing
        
        version_paras = GLOBAL_PARAS[version] if GLOBAL_PARAS else {}
        logger.warning(f"get_data_v3: fns={fns} version={version} lat={opt_crs.get('lat')} lon={opt_crs.get('lon')} year={opt_crs.get('year')} kind={opt_crs.get('kind')}")
        breaks_map = version_paras.get('breaks') or {}
        centers_map = version_paras.get('centers') or {}
        try:
            breaks = breaks_map[opt_crs.get('nscore')]
        except Exception:
            breaks = {}
        try:
            centers = centers_map[opt_crs.get('nscore')]
        except Exception:
            centers = {}

        # safe path variables (use empty string as fallback to avoid TypeError with os.path.join)
        path_para = version_paras.get('PATH_PARA', '')
        path_region_data = version_paras.get('PATH_REGION_DATA', '')
        path_global_data = version_paras.get('PATH_GLOBAL_DATA', '')

        vns, value, score, change, units, score_units, change_units, cat, coverage = [], [], [], [], {}, {}, {}, {}, {}

        for fn in fns:

            # reading full_data or Baseline
            dataset_context = self.read_dataset_context(fn) if fn.endswith(".zarr.zip") else xr.open_dataset(fn)
            with dataset_context as da:
                if isinstance(da, xr.Dataset):
                    data_var_name = list(da.data_vars.keys())[0]
                    da = da[data_var_name]

                # normalize longitudes to [-180, 180) and sort by longitude
                da = da.assign_coords(lon=(((da.lon + 180) % 360) - 180))
                da = da.sortby(da.lon)
                vn = da.name
                logger.warning(f"get_data_v3 dims: fn={fn} vn={vn} dims={list(da.dims)} sizes={dict(da.sizes)} coords={list(da.coords)}")

                _coverage = da.coverage if 'coverage' in da.attrs else ''
                if _coverage not in coverages:
                    continue

                units[vn] = da.units if 'units' in da.attrs else ''
                coverage[vn] = _coverage
                vns.append(vn)

                # optionally load corresponding fill-nan dataarray
                fillnan_fn = [i for i in (fillnan_fns or []) if vn in i]
                if fillnan_fn:
                    da_fillnan = xr.open_dataarray(fillnan_fn[0])
                else:
                    da_fillnan = None

                tmp_crs = opt_crs.copy()
                if 'cat' in da.dims:
                    tmp_crs['cat'] = opt_crs['cat'] if opt_crs.get('cat') else da.cat.values.tolist()

                # start calculating
                if 'year' in da.dims:

                    fu = smart_sel(da, tmp_crs)
                    if isinstance(fu, str): return {'INFO': fu}

                    if not da_fillnan is None:
                        fillnan = smart_sel(da_fillnan, tmp_crs)
                        if isinstance(fillnan, str): return {'INFO': fillnan}
                        fu = xr.where(np.isnan(fu), fillnan, fu)

                    # adjust base on Landcover/Vegeta_Coverage
                    if vn in ["KBDI_Fire_Risk", "FFDI_Fire_Risk", "Forest_Fire_Danger_Index"]:
                        fu = fu.load()
                        for i in range(fu.point.size):
                            Landcover = get_value_from_NSEW_tile(tmp_crs['lat'][i], tmp_crs['lon'][i], path=os.path.join(path_para,'Global_GLC_FCS30_2020'), offset=0.0015)
                            Vegeta_Coverage = (np.where((10<=Landcover) & (Landcover<=180), 1, 0).sum() / Landcover.size) if not Landcover is None else 1
                            fu.loc[{'point':i}] = fu.sel(point=i) * Vegeta_Coverage
                            print(f'INFO:     {vn}.Point.{i}.Vegeta_Coverage: {Vegeta_Coverage*100:.02f}%')

                elif 'month' in da.dims:
                    for k in ['pth', 'month', 'ssp']:
                        if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                    # only ANOMALY

                    if vn in ["Monthly_Mean_Snowfall"]: # method: fu = bl+anomaly
                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get anomaly
                        anomalys = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Anomalys*%s*' % vn, '*.nc4')) )['anomaly']
                        anomaly = smart_sel(anomalys, tmp_crs)
                        if isinstance(anomaly, str): return {'INFO': anomaly}

                        # calculate future data
                        fu = (bl + anomaly).clip(0)
                        fu.name = vn

                    # apply CHANGE

                    elif vn in ["Monthly_Mean_Runoff"]: # method: fu = bl*(1+chg/100)
                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get change
                        chgs = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Changes*%s*' % vn, '*.nc4')) )['change']
                        chg = smart_sel(chgs, tmp_crs)
                        if isinstance(chg, str): return {'INFO': chg}

                        # calculate future data
                        fu = (bl * (1 + chg/100)).clip(0)
                        fu.name = vn

                    # apply PATTERN

                    elif vn in ["Monthly_Mean_Precipitation", "Monthly_Relative_Humidity", "Monthly_Solar_Radiation", "Monthly_Wind_Speed", "Monthly_Snow_Depth"]: # method: fu = bl*(1+ptn*gmdt_GMT/100)
                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = (bl * (1 + ptn * curves/100)).clip(0)
                        fu.name = vn

                    elif vn in ["Monthly_Mean_Temperature", "Monthly_Maximum_Temperature", "Monthly_Minimum_Temperature"]: # method: fu = bl+ptn*gmdt_GMT
                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = bl + ptn * curves
                        fu.name = vn

                    elif vn in ["Monthly_Soil_Moisture"]: # including "Depth", method: fu = bl*(1+ptn*gmdt_GMT/100)
                        for k in ['depth']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = (bl.expand_dims({'pth':tmp_crs['pth']}) * (1 + ptn * curves/100)).clip(0)
                        fu.name = vn

                    elif vn in ["Monthly_Soil_Temperature"]: # including "Depth", method: fu = bl+ptn*gmdt_GMT
                        for k in ['depth']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = bl.expand_dims({'pth':tmp_crs['pth']}) + ptn * curves
                        fu.name = vn

                    elif vn in ["Monthly_Sea_Surface_Temperature"]: # including "Depth", method: fu = bl+ptn*gmdt_SST
                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('SST', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = bl.expand_dims({'pth':tmp_crs['pth']}) + ptn * curves
                        fu.name = vn

                    elif vn in ["Monthly_Sea_Water_Temperature"]: # including "Depth", method: fu = bl+ptn*gmdt_SWT
                        for k in ['depth']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('SWT', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = bl.expand_dims({'pth':tmp_crs['pth']}) + ptn * curves
                        fu.name = vn

                    elif vn in ["Monthly_Sea_Water_Salinity"]: # including "Depth", method: fu = bl+ptn*gmdt_SWS
                        for k in ['depth']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('SWS', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = (bl.expand_dims({'pth':tmp_crs['pth']}) + ptn * curves).clip(0)
                        fu.name = vn

                    elif vn in ["Monthly_Sea_Water_pH"]: # including "Depth", method: fu = bl+ptn*gmdt_SWP
                        for k in ['depth']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('SWP', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = (bl.expand_dims({'pth':tmp_crs['pth']}) + ptn * curves).clip(0,14)
                        fu.name = vn

                    elif vn in ["Monthly_Marine_Net_Primary_Production"]: # method: fu = bl+ptn*gmdt_NPP
                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('NPP', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = (bl.expand_dims({'pth':tmp_crs['pth']}) + ptn * curves).clip(0)
                        fu.name = vn

                    # others

                    else: #return {'INFO': f'The {vn} does not be found.'}
                        da = da.expand_dims(year=tmp_crs['year'])
                        fu = smart_sel(da, tmp_crs)
                        if isinstance(fu, str): return {'INFO': fu}

                else:
                    # only ANOMALY
        
                    if vn in ["Snowfall_Cat"]: # method: fu = bl+anomaly

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']: bl = bl.where(False, 0) + tmp_crs['define_baseline'][vn]

                        # get anomaly
                        anomalys = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Anomalys*%s*' % vn, '*.nc4')) )['anomaly']
                        anomaly = smart_sel(anomalys, tmp_crs)
                        if isinstance(anomaly, str): return {'INFO': anomaly}

                        # calculate future data
                        fu = (bl + anomaly).clip(0,100)
                        fu.name = vn

                    # apply CHANGE
        
                    elif vn in ["Wind_Power_Density"]: # method: fu = bl*(1+chg/100)

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']: bl = bl.where(False, 0) + tmp_crs['define_baseline'][vn]

                        # get change
                        chgs = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Changes*%s*' % vn, '*.nc4')) )['change']
                        chg = smart_sel(chgs, tmp_crs)
                        if isinstance(chg, str): return {'INFO': chg}

                        # calculate future data
                        fu = (bl * (1 + chg/100)).clip(0)
                        fu.name = vn

                    elif vn in ["Extreme_Wind_Speed", 'Land_Extreme_Wind_Speed', 'Marine_Extreme_Wind_Speed']: # including "ari", method: fu = bl*(1+chg/100)
                        for k in ['pth', 'ari', 'ssp']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']: bl = bl.where(False, 0) + tmp_crs['define_baseline'][vn]

                        # get ptn
                        chgs = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Changes*%s*' % vn, '*.nc4')) )['change']
                        chg = smart_sel(chgs, tmp_crs)
                        if isinstance(chg, str): return {'INFO': chg}

                        # calculate future data
                        fu = (bl * (1 + chg/100)).clip(0)
                        fu.name = vn

                    # apply PATTERN
                    
                    elif vn in ["Extreme_Maximum_Temperature"]: # including "ari", method: fu = bl+ptn*gmdt_GMT
                        for k in ['ari']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        da.name = f'{vn}.baseline'
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']: bl = bl.where(False, 0) + tmp_crs['define_baseline'][vn]

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptns.name = f'{vn}.{ptns.name}'
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = bl + ptn * curves
                        fu.name = vn

                    elif vn in ["Riverine_Flood_Depth", "Extreme_Precipitation", "Probable_Maximum_Precipitation"]: # including "ari", method: fu = bl*(1+ptn*gmdt_GMT/100)
                        # for k in ['pth', 'ari', 'hrs', 'ssp']:
                        #     if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        da.name = f'{vn}.baseline'
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']: bl = bl.where(False, 0) + tmp_crs['define_baseline'][vn]

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptns.name = f'{vn}.{ptns.name}'
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # calculate future data
                        curve_list = [ [ get_curve('GMT', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = (bl * (1 + ptn * curves/100)).clip(0)
                        fu.name = vn

                    elif vn in ["Mean_Sea_Level_Rise"]: # including "pth", method: fu(cm) = SLR50[SSP][Year](cm) * PTN - VLM50(cm) * nYearsFromBaseline
                        for k in ['pth', 'ssp']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get baseline
                        bl = smart_sel(da, tmp_crs)
                        if isinstance(bl, str): return {'INFO': bl}

                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl = xr.where(np.isnan(bl), fillnan, bl)

                        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']: bl = bl.where(False, 0) + tmp_crs['define_baseline'][vn]

                        # get ptn
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % vn, '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}

                        # get VLM
                        VLMs = xr.open_dataarray( os.path.join(path_para, 'VLM_IDW(v2)_pth_r.nc4') ).sel(pth=50).drop(['pth'], errors='ignore') # only use pth=50
                        VLM = smart_sel(VLMs, tmp_crs)
                        if isinstance(VLM, str): return {'INFO': VLM}

                        if VLMs.units.lower() == 'mm': VLM = VLM / 10 # convert units mm to cm

                        # calculate future data
                        bl_year = list(get_curve('SLR50', version, GLOBAL_PARAS=GLOBAL_PARAS)[tmp_crs['ssp'][0]].keys())[0]
                        n_years = xr.DataArray([i - bl_year for i in tmp_crs['year']], dims=("year"), coords={"year": tmp_crs['year']})
                        curve_list = [ [ get_curve('SLR50', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu = (ptn * curves - VLM * n_years)
                        fu = fu.where(~np.isnan(bl))
                        fu.name = vn

                        # adjust base on distance to coast
                        fu = fu.load()
                        for i in range(fu.point.size):

                            latlng = [(tmp_crs['lat'][i],tmp_crs['lon'][i])]
                            distance_coords = get_distance_coast(latlng, COASTLINE=COASTLINE, LANDLINE=LANDLINE)['Distance_Coast']
                            print(f"INFO:     Mean_Sea_Level_Rise.Point.{i} Distonce to Coast {distance_coords['kilometre']:.02f} km")

                            if distance_coords['kilometre'] > 5 and not ('define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']):
                                fu.loc[{'point':i}] = -9999

                    # apply MIXING

                    elif vn in ["Extreme_Water_Level"]: # including "ari", method: fu(m) = bl_EWL(m) + fu_SLR50(cm) / 100 + chg_EWS(m/s) * 0.03
                        for k in ['pth', 'ari', 'ssp']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}

                        # get Extreme_Water_Level baseline
                        bl_EWL = smart_sel(da, tmp_crs)
                        if isinstance(bl_EWL, str): return {'INFO': bl_EWL}
                        if not da_fillnan is None:
                            fillnan = smart_sel(da_fillnan, tmp_crs)
                            if isinstance(fillnan, str): return {'INFO': fillnan}
                            bl_EWL = xr.where(np.isnan(bl_EWL), fillnan, bl_EWL)

                        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']: bl_EWL = bl_EWL.where(False, 0) + tmp_crs['define_baseline'][vn]
        
                        # get Extreme_Wind_Speed change
                        da = xr.open_dataarray( glob.glob(os.path.join(path_global_data, '%s_%s*.nc4' % ('Global','Extreme_Wind_Speed')))[0] )
                        bl_EWS = smart_sel(da, tmp_crs)
                        if isinstance(bl_EWS, str): return {'INFO': bl_EWS}

                        if da.units.lower() == 'km/h': bl_EWS = bl_EWS / 3.6 # convert units km/h to m/s

                        da = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Changes*%s*' % 'Extreme_Wind_Speed', '*.nc4')) )['change']
                        chg = smart_sel(da, tmp_crs)
                        if isinstance(chg, str): return {'INFO': chg}
                        chg_EWS = (bl_EWS * chg/100).clip(0)

                        # calculate Mean_Sea_Level_Rise future
                        ptns = xr.open_mfdataset( glob.glob(os.path.join(path_para, 'Patterns*%s*' % "Mean_Sea_Level_Rise", '*.nc4')) )['pattern']
                        ptn = smart_sel(ptns, tmp_crs)
                        if isinstance(ptn, str): return {'INFO': ptn}
                        VLMs = xr.open_dataarray( os.path.join(path_para, 'VLM_IDW(v2)_pth_r.nc4') ).sel(pth=50).drop(['pth'], errors='ignore') # only use pth=50
                        VLM = smart_sel(VLMs, tmp_crs)
                        if isinstance(VLM, str): return {'INFO': VLM}

                        if VLMs.units.lower() == 'mm': VLM = VLM / 10 # convert units mm to cm

                        bl_year = list(get_curve('SLR50', version, GLOBAL_PARAS=GLOBAL_PARAS)[tmp_crs['ssp'][0]].keys())[0]
                        n_years = xr.DataArray([i - bl_year for i in tmp_crs['year']], dims=("year"), coords={"year": tmp_crs['year']})
                        #n_years = xr.DataArray([i - tmp_crs['year'][0] for i in tmp_crs['year']], dims=("year"), coords={"year": tmp_crs['year']})
                        curve_list = [ [ get_curve('SLR50', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year'] ] for ssp in tmp_crs['ssp'] ]
                        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
                        fu_SLR = (ptn * curves - VLM * n_years)
                        fu_SLR.name = "Mean_Sea_Level_Rise"

                        # calculate Extreme_Water_Level future
                        fu = (
                            bl_EWL +
                            fu_SLR / 100 +
                            chg_EWS * 0.03
                            ).clip(0)

                        fu = xr.where(bl_EWL==0, 0, fu)
                        fu.name = vn
                        # adjust base on distance to coast or elevation
                        fu = fu.load()
                        for i in range(fu.point.size):

                            latlng = [(tmp_crs['lat'][i],tmp_crs['lon'][i])]
                            distance_coords = get_distance_coast(latlng, COASTLINE=COASTLINE, LANDLINE=LANDLINE)['Distance_Coast']
                            print(f"INFO:     Extreme_Water_Level.Point.{i} Distonce to Coast {distance_coords['kilometre']:.02f} km")

                            if distance_coords['kilometre'] > 5 and not ('define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']):
                                fu.loc[{'point':i}] = -9999
                            # else: # testing
                            #     fu.loc[{'point':i}] = ( fu.loc[{'point':i}] - # elevation
                            #         get_value_from_NSEW_tile(tmp_crs['lat'][i], tmp_crs['lon'][i], path=os.path.join(path_para,'Global_AW3D30_DSM'), offset=0.001)
                            #         ).clip(0).mean(['lat','lon'])
                            #     print(f'INFO:     {vn}.Point.{i}.adjust.Elevation')

                    # others
        
                    else: #return {'INFO': f'The {vn} does not be found.'}
                        da = da.expand_dims(year=tmp_crs['year'])
                        fu = smart_sel(da, tmp_crs)
                        if isinstance(fu, str): return {'INFO': fu}

                fu = fu.transpose(*sorted(fu.dims)) # sort by fu.dims.names
                if 'pth' in fu.dims: tmp_adjust_pth = fu.values; tmp_adjust_pth.sort(axis=fu.dims.index('pth')); fu.values = tmp_adjust_pth # sort by fu.pth.values 27/11/2023

                fu = fu.where(~np.isinf(fu)).fillna(-9999) # fill nan and inf with 0. ?????????????????????????????

                bl = fu.isel(year=0) # default the first year is baseline year, such as: 2005 if year=2005,2050,...; 2020 if year=2020,2050,2090,...

                value.append( fu.assign_attrs(units=units[vn], coverage=_coverage, _FillValue=-9999.).round(6) )

                if 'change' in tmp_crs["kind"]:
                    if vn in [ # define calculate changes for variables list
                            'Extreme_Water_Level',
                            'Mean_Sea_Level_Rise',
                            ] or units[vn] in ["%", "PSU", "m3/m3", "degC", "days/year", "times/year", 'hours/year']:
                        change_units[vn] = units[vn]
                        tmp = fu-bl
                    else: # others calculate change%, when bl==0: if fu==0, change%=0 else 100. ????????????????????????????
                        change_units[vn] = '%'
                        tmp = (fu/bl-1)*100
                        tmp = tmp.fillna(0).clip(-100,500)

                    tmp = tmp.where(fu!=-9999., -9999.)
                    change.append( tmp.assign_attrs(units=change_units[vn], coverage=_coverage, _FillValue=-9999.).round(6) )

                if 'score' in tmp_crs["kind"]:
                    if '~' in vn: fu = 1/fu # for calulate score

                    if vn in breaks:
                        if vn in ["Monthly_Maximum_Temperature", "Monthly_Mean_Temperature", "Monthly_Minimum_Temperature"]:
                            tmp = (fu-bl).mean('month')
                            tmp.values = cluster_breaks( tmp.values.flatten(), breaks[vn] ).reshape(tmp.shape)
                        elif vn in ["Summer_Monthly_Maximum_Temperature", "Winter_Monthly_Maximum_Temperature", "Summer_Monthly_Minimum_Temperature", "Winter_Monthly_Minimum_Temperature"]:
                            tmp = fu-bl
                            tmp.values = cluster_breaks( tmp.values.flatten(), breaks[vn] ).reshape(tmp.shape)
                        else:
                            tmp = fu.copy()
                            tmp.values = cluster_breaks( tmp.values.flatten(), breaks[vn] ).reshape(tmp.shape)
                    elif vn in centers:
                        if vn in ["Extreme_Water_Level"]:
                            tmp = fu.copy()
                            tmp.values[tmp.values!=-9999] = cluster_breaks( tmp.values[tmp.values!=-9999].flatten(), centers[vn] )
                        else:
                            tmp = fu.copy()
                            tmp.values = cluster_centers( tmp.values.flatten(), centers[vn] ).reshape(tmp.shape)
                    else:
                        # if vn in ["Monthly_Mean_Precipitation"]: # only for CI_API
                        #     tmp = xr.open_dataarray(os.path.join(path_para, f"Global_Mean_Precipitation_CV_AR6_risk_score_{tmp_crs['nscore']}.nc4"))
                        #     tmp = smart_sel(tmp, tmp_crs)
                        #     if isinstance(tmp, str): return tmp
                        #     tmp = tmp.transpose(*sorted(tmp.dims))
                        #     tmp.name = vn
                        if vn in ["Monthly_Mean_Precipitation"]:
                            # tmp = raster2xr(os.path.join(path_para, f"Global_Mean_Precipitation_CV_AR6.tif"), return_header = False)
                            if rio is None:
                                return {'INFO': 'Raster processing requires rasterio (rio) to be installed on the server.'}
                            tmp = rio.open_rasterio(os.path.join(path_para, f"Global_Mean_Precipitation_CV_AR6.tif")).sel(band=1).drop_vars(['band','spatial_ref'], errors='ignore').rename({'y':'lat','x':'lon'})
                            if '_FillValue' in tmp.attrs: tmp = tmp.where(np.float32(tmp) != np.float32(tmp._FillValue))
                            tmp = ( np.fabs(fu.sum('month')/bl.sum('month') - 1) * 100 / smart_sel(tmp, tmp_crs) * tmp_crs['nscore'] + 1 ).clip(1, tmp_crs['nscore']).astype(int)
                            if isinstance(tmp, str): return tmp
                            tmp = tmp.transpose(*sorted(tmp.dims))
                            tmp.name = vn
                        elif vn in ["Summer_Monthly_Mean_Precipitation", "Winter_Monthly_Mean_Precipitation"]:
                            # tmp = raster2xr(os.path.join(path_para, f"Global_{vn}_CV_AR6.tif"), return_header = False)
                            if rio is None:
                                return {'INFO': 'Raster processing requires rasterio (rio) to be installed on the server.'}
                            tmp = rio.open_rasterio(os.path.join(path_para, f"Global_{vn}_CV_AR6.tif")).sel(band=1).drop_vars(['band','spatial_ref'], errors='ignore').rename({'y':'lat','x':'lon'})
                            if '_FillValue' in tmp.attrs: tmp = tmp.where(np.float32(tmp) != np.float32(tmp._FillValue))
                            tmp = ( np.fabs(fu/bl - 1) * 100 / smart_sel(tmp, tmp_crs) * tmp_crs['nscore'] + 1 ).clip(1, tmp_crs['nscore']).astype(int)
                            if isinstance(tmp, str): return tmp
                            tmp = tmp.transpose(*sorted(tmp.dims))
                            tmp.name = vn
                        elif "SPEI_Drought_Probability" in vn:
                            tmp = xr.open_dataarray(os.path.join(path_para, f"Global_Aridity_Index_risk_score_{tmp_crs['nscore']}.nc4"))
                            tmp = ( smart_sel(tmp, tmp_crs) * (1 + (fu-bl)/100) ).clip(1, tmp_crs['nscore'])                
                            if isinstance(tmp, str): return tmp
                            tmp = tmp.transpose(*sorted(tmp.dims))
                            tmp.name = vn
                        else:
                            if 'month' in fu.dims:
                                tmp = fu.mean('month') * np.nan
                            else:
                                tmp = fu * np.nan

                    score_units[vn] = f"1-{tmp_crs['nscore']}"
                    score.append( tmp.fillna(-9999.).assign_attrs(units=score_units[vn], coverage=_coverage, _FillValue=-9999.) )

        # use a safe fallback if email not provided in opt_crs
        email = opt_crs.get('email') or 'no_email'
        # sanitize simple problematic characters for filenames
        email_safe = str(email).replace('@', '_at_').replace('/', '_')
        ofn_header = f"{email_safe}_{uuid.uuid4()}"

        ###### return Dataset.to_dict()
        if opt_crs["format"].lower()=='dataset':
            results = {'INFO': "Using Pyhton - xr.Dataset.from_dict(results['data']) convert data to Dataset."}
            attrs = dict( Author='Zhaoquan.Yu', Source='https://www.climateinsights.global/GCD_API_v3', Generated=f'{datetime.datetime.now()}.NZ' )

            if 'data' in opt_crs["kind"]:
                data = xr.merge( value, compat='override' ).fillna(-9999.).round(6)
                attrs_list = list(data.attrs)
                for attr in attrs_list: del data.attrs[attr]
                data = data.assign_attrs(attrs).to_dict()
                data['coords']['lon'] = {'dims': ('point',), 'attrs': {}, 'data': opt_crs["lon"]}
                data['coords']['lat'] = {'dims': ('point',), 'attrs': {}, 'data': opt_crs["lat"]}
                results.update({'data': data})

            if 'change' in opt_crs["kind"]:
                data = xr.merge( change, compat='override' ).fillna(-9999.).round(6)
                attrs_list = list(data.attrs)
                for attr in attrs_list: del data.attrs[attr]
                data = data.assign_attrs(attrs).to_dict()
                data['coords']['lon'] = {'dims': ('point',), 'attrs': {}, 'data': opt_crs["lon"]}
                data['coords']['lat'] = {'dims': ('point',), 'attrs': {}, 'data': opt_crs["lat"]}
                results.update({'change': data})

            if 'score' in opt_crs["kind"]:
                data = xr.merge( score, compat='override' ).fillna(-9999.)
                attrs_list = list(data.attrs)
                for attr in attrs_list: del data.attrs[attr]
                data = data.assign_attrs(attrs).to_dict()
                data['coords']['lon'] = {'dims': ('point',), 'attrs': {}, 'data': opt_crs["lon"]}
                data['coords']['lat'] = {'dims': ('point',), 'attrs': {}, 'data': opt_crs["lat"]}
                results.update({'score': data})

            return results

        ###### return dict as v3
        elif opt_crs["format"].lower()=='json':
            value_dict, change_dict, score_dict, dims_dict, coords_dict = {}, {}, {}, {}, {}

            for i in range(len(value)):
                tmp = value[i].round(6).to_dict()
                value_dict[ tmp['name'] ] = tmp['data']
                dims_dict[ tmp['name'] ] = tmp['dims']
                # coords_dict[ tmp['name'] ] = {k : tmp['coords'][k]['data'] for k in tmp['coords']}

            for i in range(len(change)):
                change_dict[ change[i].name ] = change[i].round(6).to_dict()['data']

            for i in range(len(score)):
                score_dict[ score[i].name ] = score[i].to_dict()['data']

            father = traceback.extract_stack()[-2][2]
            if father in ['api_region_data_v3']:
                results = {
                    'INFO' : 'Please be careful to check whether the coordinate point you query is in the region you specified, even if the coordinate point is not in the region, API will return the data of the nearest point in the region.',
                    'dims' : dims_dict
                    }
            else:
                results = {'dims' : dims_dict}

            if value_dict and 'data' in opt_crs["kind"]:
                results.update({'data' : value_dict, 'units' : units, 'coverage' : coverage})
            if change_dict and 'change' in opt_crs["kind"]:
                results.update({'change' : change_dict, 'change_units' : change_units, 'coverage' : coverage})
            if score_dict and 'score' in opt_crs["kind"]:
                results.update({'score' : score_dict, 'score_units' : score_units, 'coverage' : coverage})

            return results
def get_zarr_dataset_service() -> ZarrDatasetService:
    return ZarrDatasetService(
        account_url=settings.azure_storage_account_url,
        container_name=settings.azure_storage_container_name,
    )
