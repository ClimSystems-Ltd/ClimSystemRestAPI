from __future__ import annotations

import datetime
import importlib
import glob
import os
import traceback
import shutil
import tempfile
import zipfile
import io
import uuid
from typing import Any, Callable

import numpy as np
import xarray as xr
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient

from climsystem_restapi.core.config import settings


CurveFn = Callable[[str, str], Any]
DistanceFn = Callable[[list[tuple[float, float]]], Any]
TileFn = Callable[..., Any]


class EngineDependencies:
    def __init__(
        self,
        get_curve_fn: CurveFn | None = None,
        get_distance_coast_fn: DistanceFn | None = None,
        get_value_from_nsew_tile_fn: TileFn | None = None,
        cluster_centers_fn: Callable[[Any, Any], Any] | None = None,
        cluster_breaks_fn: Callable[[Any, Any], Any] | None = None,
    ) -> None:
        self.get_curve = get_curve_fn
        self.get_distance_coast = get_distance_coast_fn
        self.get_value_from_nsew_tile = get_value_from_nsew_tile_fn
        self.cluster_centers = cluster_centers_fn
        self.cluster_breaks = cluster_breaks_fn

        self._missing_dependencies = [
            name
            for name, value in [
                ("get_curve", self.get_curve),
                ("get_distance_coast", self.get_distance_coast),
                ("get_value_from_nsew_tile", self.get_value_from_nsew_tile),
                ("cluster_centers", self.cluster_centers),
                ("cluster_breaks", self.cluster_breaks),
            ]
            if value is None
        ]

    @staticmethod
    def _load_rioxarray():
        return importlib.import_module("rioxarray")


class ZarrDatasetService:
    def __init__(self, account_url: str, container_name: str, dependencies: EngineDependencies | None = None) -> None:
        self._account_url = account_url
        self._container_name = container_name
        self.dependencies = dependencies or EngineDependencies()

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

                zarr_root = self._find_zarr_root(extract_dir)
                dataset = self._open_zarr_dataset(zarr_root)
                # load into memory so we can safely remove the extracted files
                dataset = dataset.load()
                return dataset
            finally:
                shutil.rmtree(extract_dir, ignore_errors=True)
        finally:
            try:
                os.remove(tmp_zip_path.name)
            except Exception:
                pass

    async def get_info_v3(self, fns, version, cat, GLOBAL_PARAS=None):
        vns, units, results, resolution, source, coverage = [], {}, {}, {}, {}, {}
        for fn in fns:
            ds = xr.open_dataset(fn)
            ds.close()
            vn = list(ds.data_vars.keys())[0]
            if not (cat == ["__no__"] and "cat" in ds.coords):
                vns.append(vn)
                units[vn] = ds[vn].units if "units" in ds[vn].attrs else ds.units if "units" in ds.attrs else ""
                source[vn] = ds[vn].source if "source" in ds[vn].attrs else ds.source if "source" in ds.attrs else ""
                coverage[vn] = ds[vn].coverage if "coverage" in ds[vn].attrs else ds.coverage if "coverage" in ds.attrs else ""
                resolution[vn] = str(abs(np.diff(ds.lat[0:2]).round(6)[0]))

                for k in ds.coords:
                    if k not in results:
                        results[k] = ds.coords[k].values.tolist()
                    else:
                        results[k] = np.union1d(results[k], ds.coords[k].values.tolist()).tolist()

                ptn_fn = (
                    glob.glob(os.path.join(GLOBAL_PARAS[version]["PATH_PARA"], "Patterns*%s*" % list(ds.data_vars.keys())[0], "*.nc4"))
                    + glob.glob(os.path.join(GLOBAL_PARAS[version]["PATH_PARA"], "Change*%s*" % list(ds.data_vars.keys())[0], "*.nc4"))
                )
                if ptn_fn:
                    ds = xr.open_mfdataset(ptn_fn, combine="by_coords")
                    ds.close()
                    for k in ds.coords:
                        if k not in results:
                            results[k] = ds.coords[k].values.tolist()
                        else:
                            results[k] = np.union1d(results[k], ds.coords[k].values.tolist()).tolist()

        results["variable"] = vns
        results["units"] = units
        results["source"] = source
        results["coverage"] = coverage
        results["resolution"] = resolution

        if "ssp" not in results:
            results["ssp"] = np.intersect1d(
                list(self.dependencies.get_curve("GMT", version, GLOBAL_PARAS=GLOBAL_PARAS).keys()),
                list(self.dependencies.get_curve("SLR", version, GLOBAL_PARAS=GLOBAL_PARAS).keys()),
            ).tolist()
        if "year" not in results:
            k = results["ssp"][0]
            results["year"] = np.intersect1d(
                list(self.dependencies.get_curve("GMT", version, GLOBAL_PARAS=GLOBAL_PARAS)[k].keys()),
                list(self.dependencies.get_curve("SLR", version, GLOBAL_PARAS=GLOBAL_PARAS)[k].keys()),
            ).tolist()

        for k in results:
            if k in ["lat", "lon"] and results[k]:
                results[k] = [np.floor(min(results[k])), np.ceil(max(results[k]))]

        return dict(sorted([(k, v) for k, v in results.items() if v], reverse=True))

    async def get_data_v3(
        self,
        file_names,
        version,
        opt_crs,
        fillnan_fns=None,
        coverages=("land", "ocean", "global", "coast", ""),
        GLOBAL_PARAS=None,
        COASTLINE=None,
        LANDLINE=None,
        smart_sel=None,
    ):
        if smart_sel is None:
            raise ValueError("smart_sel is required")

        breaks = GLOBAL_PARAS[version]["breaks"][opt_crs["nscore"]]
        centers = GLOBAL_PARAS[version]["centers"][opt_crs["nscore"]]

        vns, value, score, change, units, score_units, change_units, cat, coverage = [], [], [], [], {}, {}, {}, {}, {}

        for filename in file_names:
            da = self.read_dataset(filename)
            da = da.assign_coords(lon=(((da.lon + 180) % 360) - 180))
            da = da.sortby(da.lon)
            vn = da.name

            _coverage = da.coverage if "coverage" in da.attrs else ""
            if _coverage not in coverages:
                continue

            units[vn] = da.units if "units" in da.attrs else ""
            coverage[vn] = _coverage
            vns.append(vn)

            fillnan_fn = [i for i in (fillnan_fns or []) if vn in i]
            if fillnan_fn:
                da_fillnan = self.read_dataset(fillnan_fn[0])
            else:
                da_fillnan = None

            tmp_crs = opt_crs.copy()
            if "cat" in da.dims:
                tmp_crs["cat"] = opt_crs["cat"] if opt_crs["cat"] else da.cat.values.tolist()

            if "year" in da.dims:
                fu = smart_sel(da, tmp_crs)
                if isinstance(fu, str):
                    return {"INFO": fu}

                if da_fillnan is not None:
                    fillnan = smart_sel(da_fillnan, tmp_crs)
                    if isinstance(fillnan, str):
                        return {"INFO": fillnan}
                    fu = xr.where(np.isnan(fu), fillnan, fu)

                if vn in ["KBDI_Fire_Risk", "FFDI_Fire_Risk", "Forest_Fire_Danger_Index"]:
                    fu = fu.load()
                    for i in range(fu.point.size):
                        landcover = self.dependencies.get_value_from_nsew_tile(
                            tmp_crs["lat"][i],
                            tmp_crs["lon"][i],
                            path=os.path.join(GLOBAL_PARAS[version]["PATH_PARA"], "Global_GLC_FCS30_2020"),
                            offset=0.0015,
                        )
                        vegeta_coverage = (
                            np.where((10 <= landcover) & (landcover <= 180), 1, 0).sum() / landcover.size
                            if landcover is not None
                            else 1
                        )
                        fu.loc[{"point": i}] = fu.sel(point=i) * vegeta_coverage

            elif "month" in da.dims:
                for k in ["pth", "month", "ssp"]:
                    if not tmp_crs[k]:
                        return {"INFO": f"{vn}.{k} can not Null."}

                if vn in ["Monthly_Mean_Snowfall"]:
                    bl = smart_sel(da, tmp_crs)
                    if isinstance(bl, str):
                        return {"INFO": bl}
                    if da_fillnan is not None:
                        fillnan = smart_sel(da_fillnan, tmp_crs)
                        if isinstance(fillnan, str):
                            return {"INFO": fillnan}
                        bl = xr.where(np.isnan(bl), fillnan, bl)
                    anomalys = self.read_dataset(glob.glob(os.path.join(GLOBAL_PARAS[version]["PATH_PARA"], "Anomalys*%s*" % vn, "*.nc4"))[0])
                    anomaly = smart_sel(anomalys, tmp_crs)
                    if isinstance(anomaly, str):
                        return {"INFO": anomaly}
                    fu = (bl + anomaly).clip(0)
                    fu.name = vn
                else:
                    da = da.expand_dims(year=tmp_crs["year"])
                    fu = smart_sel(da, tmp_crs)
                    if isinstance(fu, str):
                        return {"INFO": fu}
            else:
                da = da.expand_dims(year=tmp_crs["year"])
                fu = smart_sel(da, tmp_crs)
                if isinstance(fu, str):
                    return {"INFO": fu}

            fu = fu.transpose(*sorted(fu.dims))
            if "pth" in fu.dims:
                tmp_adjust_pth = fu.values
                tmp_adjust_pth.sort(axis=fu.dims.index("pth"))
                fu.values = tmp_adjust_pth

            fu = fu.where(~np.isinf(fu)).fillna(-9999)
            bl = fu.isel(year=0)
            value.append(fu.assign_attrs(units=units[vn], coverage=_coverage, _FillValue=-9999.0).round(6))

            if "change" in opt_crs["kind"]:
                if vn in ["Extreme_Water_Level", "Mean_Sea_Level_Rise"] or units[vn] in ["%", "PSU", "m3/m3", "degC", "days/year", "times/year", "hours/year"]:
                    change_units[vn] = units[vn]
                    tmp = fu - bl
                else:
                    change_units[vn] = "%"
                    tmp = (fu / bl - 1) * 100
                    tmp = tmp.fillna(0).clip(-100, 500)

                tmp = tmp.where(fu != -9999.0, -9999.0)
                change.append(tmp.assign_attrs(units=change_units[vn], coverage=_coverage, _FillValue=-9999.0).round(6))

            if "score" in opt_crs["kind"]:
                if "~" in vn:
                    fu = 1 / fu

                if vn in breaks:
                    tmp = fu.copy()
                    tmp.values = self.dependencies.cluster_breaks(tmp.values.flatten(), breaks[vn]).reshape(tmp.shape)
                elif vn in centers:
                    tmp = fu.copy()
                    tmp.values = self.dependencies.cluster_centers(tmp.values.flatten(), centers[vn]).reshape(tmp.shape)
                else:
                    tmp = fu * np.nan

                score_units[vn] = f"1-{opt_crs['nscore']}"
                score.append(tmp.fillna(-9999.0).assign_attrs(units=score_units[vn], coverage=_coverage, _FillValue=-9999.0))

        ofn_header = f"{opt_crs['email']}_{uuid.uuid4()}"

        if opt_crs["format"].lower() == "dataset":
            results = {"INFO": "Using Pyhton - xr.Dataset.from_dict(results['data']) convert data to Dataset."}
            attrs = dict(Author="Zhaoquan.Yu", Source="https://www.climateinsights.global/GCD_API_v3", Generated=f"{datetime.datetime.now()}.NZ")

            if "data" in opt_crs["kind"]:
                data = xr.merge(value, compat="override").fillna(-9999.0).round(6)
                attrs_list = list(data.attrs)
                for attr in attrs_list:
                    del data.attrs[attr]
                data = data.assign_attrs(attrs).to_dict()
                data["coords"]["lon"] = {"dims": ("point",), "attrs": {}, "data": opt_crs["lon"]}
                data["coords"]["lat"] = {"dims": ("point",), "attrs": {}, "data": opt_crs["lat"]}
                results.update({"data": data})

            if "change" in opt_crs["kind"]:
                data = xr.merge(change, compat="override").fillna(-9999.0).round(6)
                attrs_list = list(data.attrs)
                for attr in attrs_list:
                    del data.attrs[attr]
                data = data.assign_attrs(attrs).to_dict()
                data["coords"]["lon"] = {"dims": ("point",), "attrs": {}, "data": opt_crs["lon"]}
                data["coords"]["lat"] = {"dims": ("point",), "attrs": {}, "data": opt_crs["lat"]}
                results.update({"change": data})

            if "score" in opt_crs["kind"]:
                data = xr.merge(score, compat="override").fillna(-9999.0)
                attrs_list = list(data.attrs)
                for attr in attrs_list:
                    del data.attrs[attr]
                data = data.assign_attrs(attrs).to_dict()
                data["coords"]["lon"] = {"dims": ("point",), "attrs": {}, "data": opt_crs["lon"]}
                data["coords"]["lat"] = {"dims": ("point",), "attrs": {}, "data": opt_crs["lat"]}
                results.update({"score": data})

            return results

        elif opt_crs["format"].lower() == "json":
            value_dict, change_dict, score_dict, dims_dict = {}, {}, {}, {}

            for i in range(len(value)):
                tmp = value[i].round(6).to_dict()
                value_dict[tmp["name"]] = tmp["data"]
                dims_dict[tmp["name"]] = tmp["dims"]

            for i in range(len(change)):
                change_dict[change[i].name] = change[i].round(6).to_dict()["data"]

            for i in range(len(score)):
                score_dict[score[i].name] = score[i].to_dict()["data"]

            father = traceback.extract_stack()[-2][2]
            if father in ["api_region_data_v3"]:
                results = {
                    "INFO": "Please be careful to check whether the coordinate point you query is in the region you specified, even if the coordinate point is not in the region, API will return the data of the nearest point in the region.",
                    "dims": dims_dict,
                }
            else:
                results = {"dims": dims_dict}

            if value_dict and "data" in opt_crs["kind"]:
                results.update({"data": value_dict, "units": units, "coverage": coverage})
            if change_dict and "change" in opt_crs["kind"]:
                results.update({"change": change_dict, "change_units": change_units, "coverage": coverage})
            if score_dict and "score" in opt_crs["kind"]:
                results.update({"score": score_dict, "score_units": score_units, "coverage": coverage})

            return results

        raise ValueError(f"Unsupported format: {opt_crs['format']}")


def get_zarr_dataset_service() -> ZarrDatasetService:
    return ZarrDatasetService(
        account_url=settings.azure_storage_account_url,
        container_name=settings.azure_storage_container_name,
    )
