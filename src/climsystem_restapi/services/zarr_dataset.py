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

from climsystem_restapi.services.CalculateFutureProcessor import CalculateFutureProcessor
from climsystem_restapi.services.GetAnomalyProcessor import GetAnomalyProcessor
from climsystem_restapi.services.GetChangeProcessor import GetChangeProcessor
from climsystem_restapi.services.GetBaselineProcessor import GetBaselineProcessor
from climsystem_restapi.services.GetPatternProcessor import GetPatternProcessor
from climsystem_restapi.services.SeaLevelRiseProcessor import SeaLevelRiseProcessor
from climsystem_restapi.services.ExtremeWaterLevelProcessor import ExtremeWaterLevelProcessor
from climsystem_restapi.services.zarr_dataset_config import PROCESSOR_CLASS_MAP, VARIABLE_PIPELINE_CONFIG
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
        # build processor instances (if available) so callers can dispatch
        self._baseline_processor = GetBaselineProcessor()
        self._anomaly_processor = GetAnomalyProcessor()
        self._change_processor = GetChangeProcessor()
        self._pattern_processor = GetPatternProcessor()
        self._future_processor = CalculateFutureProcessor()
        self._processor_registry = self._init_processors()

    def _get_baseline(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version):
        return self._baseline_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version)

    def _init_processors(self) -> dict:
        """Dynamically import and instantiate processors listed in PROCESSOR_CLASS_MAP.

        Missing processor modules are skipped with a warning; original
        branching logic remains as a fallback.
        """
        registry: dict = {}
        import importlib
        for var_name, cls_name in PROCESSOR_CLASS_MAP.items():
            try:
                module = importlib.import_module(f"climsystem_restapi.services.{cls_name}")
                cls = getattr(module, cls_name)
                try:
                    instance = cls(self)
                except TypeError:
                    instance = cls()
                registry[var_name] = instance
            except Exception:
                logger.warning(f"Processor {cls_name} for variable {var_name} not available: will use fallback logic")
        return registry

    def _build_curve_da(self, curve_type, tmp_crs, GLOBAL_PARAS, version):
        curve_list = [
            [get_curve(curve_type, version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year']]
            for ssp in tmp_crs['ssp']
        ]
        return xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})

    def _expand_baseline_if_needed(self, baseline, tmp_crs, expand_pth):
        if expand_pth and tmp_crs.get('pth'):
            return baseline.expand_dims({'pth': tmp_crs['pth']})
        return baseline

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

    def _run_variable_pipeline(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        vn = da.name
        config = VARIABLE_PIPELINE_CONFIG.get(vn)
        if not config:
            return None

        for key in config.get('required_keys', []):
            if not tmp_crs.get(key):
                return f'{vn}.{key} can not Null.'

        context = {}
        for step in config.get('steps', []):
            step_type = step.get('type')

            if step_type == 'baseline':
                baseline = self._baseline_processor.calculate(
                    da,
                    tmp_crs,
                    da_fillnan,
                    GLOBAL_PARAS,
                    version,
                    apply_define_baseline=step.get('apply_define_baseline', config.get('apply_define_baseline', False)),
                )
                if isinstance(baseline, str):
                    return baseline
                baseline = self._expand_baseline_if_needed(baseline, tmp_crs, step.get('expand_pth', config.get('expand_pth', False)))
                context[step.get('output', 'baseline')] = baseline
                continue

            if step_type == 'anomaly':
                anomaly = self._anomaly_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version)
                if isinstance(anomaly, str):
                    return anomaly
                context[step.get('output', 'delta')] = anomaly
                continue

            if step_type == 'change':
                change = self._change_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version)
                if isinstance(change, str):
                    return change
                context[step.get('output', 'delta')] = change
                continue

            if step_type == 'pattern':
                ptn = self._pattern_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version)
                if isinstance(ptn, str):
                    return ptn
                curve_da = self._build_curve_da(step.get('curve', config.get('curve', 'GMT')), tmp_crs, GLOBAL_PARAS, version)
                context[step.get('output', 'delta')] = ptn * curve_da
                continue

            if step_type == 'future':
                baseline = context.get(step.get('baseline', 'baseline'))
                delta = context.get(step.get('delta', 'delta'))
                if baseline is None:
                    return f'{vn}.baseline can not Null.'
                if delta is None:
                    return f'{vn}.delta can not Null.'
                fu = self._future_processor.calculate(
                    da,
                    tmp_crs,
                    da_fillnan,
                    GLOBAL_PARAS,
                    version,
                    baseline=baseline,
                    delta=delta,
                    mode=step.get('mode', config.get('future_mode', 'add')),
                    clip=step.get('clip', config.get('clip')),
                )
                if isinstance(fu, str):
                    return fu
                context[step.get('output', 'future')] = fu
                continue

            if step_type == 'special':
                processor = self._processor_registry.get(step['processor'])
                if processor is None:
                    return f'Processor {step["processor"]} for {vn} not available.'
                return processor.calculate(
                    da,
                    tmp_crs,
                    da_fillnan,
                    GLOBAL_PARAS,
                    version,
                    COASTLINE=kwargs.get('COASTLINE'),
                    LANDLINE=kwargs.get('LANDLINE'),
                )

            return f'Unsupported pipeline step type: {step_type}'

        return context.get('future') or context.get('baseline') or context.get('delta')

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
                    fu = self._run_variable_pipeline(
                        da,
                        tmp_crs,
                        da_fillnan,
                        GLOBAL_PARAS,
                        version,
                        COASTLINE=COASTLINE,
                        LANDLINE=LANDLINE,
                    )
                    if fu is None:
                        da = da.expand_dims(year=tmp_crs['year'])
                        fu = smart_sel(da, tmp_crs)
                        if isinstance(fu, str): return {'INFO': fu}
                    elif isinstance(fu, str):
                        return {'INFO': fu}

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
                        processor = self._processor_registry.get(vn)
                        fu = processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, apply_define_baseline=True)
                        if isinstance(fu, str): return {'INFO': fu}

                    elif vn in ["Extreme_Wind_Speed", 'Land_Extreme_Wind_Speed', 'Marine_Extreme_Wind_Speed']: # including "ari", method: fu = bl*(1+chg/100)
                        for k in ['pth', 'ari', 'ssp']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}
                        processor = self._processor_registry.get(vn)
                        fu = processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, apply_define_baseline=True)
                        if isinstance(fu, str): return {'INFO': fu}

                    # apply PATTERN
                    
                    elif vn in ["Extreme_Maximum_Temperature"]: # including "ari", method: fu = bl+ptn*gmdt_GMT
                        for k in ['ari']:
                            if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}
                        processor = self._processor_registry.get(vn)
                        fu = processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, apply_define_baseline=True)
                        if isinstance(fu, str): return {'INFO': fu}

                    elif vn in ["Riverine_Flood_Depth", "Extreme_Precipitation", "Probable_Maximum_Precipitation"]: # including "ari", method: fu = bl*(1+ptn*gmdt_GMT/100)
                        # for k in ['pth', 'ari', 'hrs', 'ssp']:
                        #     if not tmp_crs[k]: return {'INFO': f'{vn}.{k} can not Null.'}
                        processor = self._processor_registry.get(vn)
                        fu = processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, apply_define_baseline=True)
                        if isinstance(fu, str): return {'INFO': fu}

                    elif vn in ["Mean_Sea_Level_Rise"]: # including "pth", method: fu(cm) = SLR50[SSP][Year](cm) * PTN - VLM50(cm) * nYearsFromBaseline
                        processor = self._processor_registry.get(vn)
                        fu = processor.calculate(
                            da,
                            tmp_crs,
                            da_fillnan,
                            GLOBAL_PARAS,
                            version,
                            COASTLINE=COASTLINE,
                        )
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
