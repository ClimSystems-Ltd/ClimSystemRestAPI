"""Climate data for a job: Data / Score / Change datasets for all its sites.

The worker asks the climate data API once per chunk of sites (all variables,
scenarios and years in one call) and gets back the three datasets as
``xr.Dataset.to_dict()`` JSON, the same shape the old report engine saved as
*_Data.nc, *_Score.nc and *_Change.nc. Missing values come back as -9999.
"""

from __future__ import annotations

import glob
import logging
import os
from dataclasses import dataclass, field
from typing import Any

import httpx
import numpy as np
import xarray as xr

from report_worker.config import WorkerSettings

logger = logging.getLogger(__name__)

FILL_VALUE = -9999.0
MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
PERCENTILES = [5, 50, 95]
ARI = 100
HRS = 24
NSCORE = 10


@dataclass
class ClimateData:
    data: xr.Dataset
    score: xr.Dataset
    change: xr.Dataset
    # Per-site index information (elevation, climate zone ...), keyed by point.
    information: dict[int, dict[str, Any]] = field(default_factory=dict)
    source: str = ""


class ClimateDataError(RuntimeError):
    pass


def _clean(ds: xr.Dataset) -> xr.Dataset:
    ds = ds.where(ds != FILL_VALUE)
    if "month" in ds.coords and np.issubdtype(ds["month"].dtype, np.number):
        ds = ds.assign_coords(month=[MONTH_ABBR[int(m) - 1] for m in ds["month"].values])
    return ds


def _from_dict(payload: dict[str, Any]) -> xr.Dataset:
    # JSON turns tuples into lists; from_dict wants dims as tuples.
    for section in ("coords", "data_vars"):
        for item in payload.get(section, {}).values():
            if isinstance(item.get("dims"), list):
                item["dims"] = tuple(item["dims"])
    return xr.Dataset.from_dict(payload)


class ClimateApiClient:
    def __init__(self, settings: WorkerSettings, transport: httpx.BaseTransport | None = None) -> None:
        if settings.climate_data_mock and transport is None:
            from report_worker.engine import demo

            logger.warning("CLIMATE_DATA_MOCK is on: reports use synthetic climate data")
            transport = demo.transport(settings.climate_api_data_path, settings.climate_api_index_path)
            settings = settings.model_copy(
                update={
                    "climate_api_url": settings.climate_api_url or "http://mock-climate-api",
                    "climate_api_key": settings.climate_api_key or "mock",
                    "climate_api_email": settings.climate_api_email or "mock@example.com",
                }
            )
        if not settings.climate_api_url:
            raise ClimateDataError("CLIMATE_API_URL is not set")
        if not settings.climate_api_key or not settings.climate_api_email:
            raise ClimateDataError("CLIMATE_API_KEY and CLIMATE_API_EMAIL must both be set")
        self._settings = settings
        headers = {"Accept": "application/json"}
        if settings.climate_api_key:
            headers["X-API-Key"] = settings.climate_api_key
        self._client = httpx.Client(
            base_url=settings.climate_api_url.rstrip("/"),
            headers=headers,
            timeout=settings.climate_api_timeout_seconds,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _payload(self, lats, lons, ssps, years, variables) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "format": "dataset",
            "compress": "no",
            "kind": ["data", "change", "score"],
            "lat": list(lats),
            "lon": list(lons),
            "ssp": list(ssps),
            "year": list(years),
            "variable": list(variables),
            "pth": PERCENTILES,
            "ari": [ARI],
            "hrs": [HRS],
            "nscore": NSCORE,
            # Same defaults as CSRD_Reporting_System_Website's /api/v3/app/ requests.
            "dist_coast": 5,
            "dist_vegetation": 0.15,
            "depth": [0],
            "cat": [],
            "month": list(range(1, 13)),
        }
        # key and email are required by /api/v3/app.
        payload["key"] = self._settings.climate_api_key
        payload["email"] = self._settings.climate_api_email
        if self._settings.climate_api_zarr_path:
            payload["zarr_path"] = self._settings.climate_api_zarr_path
        return payload

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self._client.post(self._settings.climate_api_data_path, json=payload)
            except httpx.TransportError as exc:
                last_error = exc
                logger.warning("Climate API call failed (attempt %d): %s", attempt + 1, exc)
                continue
            if response.status_code >= 500:
                last_error = ClimateDataError(f"Climate API {response.status_code}: {response.text[:300]}")
                logger.warning("%s (attempt %d)", last_error, attempt + 1)
                continue
            if response.status_code != 200:
                raise ClimateDataError(f"Climate API {response.status_code}: {response.text[:300]}")
            body = response.json()
            if not all(k in body for k in ("data", "score", "change")):
                raise ClimateDataError(f"Climate API returned no data: {str(body.get('INFO', body))[:300]}")
            return body
        raise ClimateDataError(f"Climate API unavailable: {last_error}")

    def _information(self, lat: float, lon: float) -> dict[str, Any]:
        path = self._settings.climate_api_index_path
        if not path:
            return {}
        params = {
            "latlng": f"{lat},{lon}",
            "nscore": NSCORE,
            "index": "climate_zone+elevation+earthquake+cyclone+tsunami",
        }
        if self._settings.climate_api_key:
            params["key"] = self._settings.climate_api_key
        try:
            response = self._client.get(path, params=params)
            response.raise_for_status()
            return response.json()
        except Exception as exc:  # site information is optional in the report
            logger.warning("Site information unavailable for %s,%s: %s", lat, lon, exc)
            return {}

    def fetch(self, sites, ssps, years, variables) -> ClimateData:
        chunk = max(1, self._settings.climate_api_sites_per_call)
        parts: dict[str, list[xr.Dataset]] = {"data": [], "score": [], "change": []}
        for start in range(0, len(sites), chunk):
            batch = sites[start : start + chunk]
            body = self._post(
                self._payload([s["lat"] for s in batch], [s["lon"] for s in batch], ssps, years, variables)
            )
            for kind in parts:
                ds = _clean(_from_dict(body[kind]))
                ds = ds.drop_vars(["lat", "lon"], errors="ignore")
                ds = ds.assign_coords(point=np.arange(start, start + len(batch)))
                parts[kind].append(ds)
        information = {i: self._information(s["lat"], s["lon"]) for i, s in enumerate(sites)}
        return ClimateData(
            data=xr.concat(parts["data"], dim="point"),
            score=xr.concat(parts["score"], dim="point"),
            change=xr.concat(parts["change"], dim="point"),
            information={k: v for k, v in information.items() if v},
            source="MOCK synthetic data" if self._settings.climate_data_mock else self._settings.climate_api_url,
        )


def load_from_dir(path: str) -> ClimateData:
    """Read the *_Data.nc / *_Score.nc / *_Change.nc files the old engine wrote."""

    def one(kind: str) -> xr.Dataset:
        found = sorted(glob.glob(os.path.join(path, f"*{kind}.nc")))
        if not found:
            raise ClimateDataError(f"No *{kind}.nc in {path}")
        with xr.open_dataset(found[0]) as ds:
            return _clean(ds.load())

    data = one("Data")
    information: dict[int, dict[str, Any]] = {}
    raw = data.attrs.get("Information")
    if raw:
        try:
            import ast

            information = {int(k): v for k, v in ast.literal_eval(raw).items()}
        except (ValueError, SyntaxError):
            information = {}
    return ClimateData(data=data, score=one("Score"), change=one("Change"), information=information, source=path)


def get_climate_data(settings: WorkerSettings, sites, ssps, years, variables) -> ClimateData:
    if settings.climate_data_dir:
        return load_from_dir(settings.climate_data_dir)
    if settings.climate_data_ci_version or settings.climate_data_ci_file:
        from report_worker.ci_data import get_ci_climate_data

        return get_ci_climate_data(settings, sites, ssps, years, variables)
    client = ClimateApiClient(settings)
    try:
        return client.fetch(sites, ssps, years, variables)
    finally:
        client.close()
