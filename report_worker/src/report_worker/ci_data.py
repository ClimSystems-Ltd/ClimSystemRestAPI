"""Climate data from a CI data request response.

The CI data request output is organised as request ID -> variable name -> list
of records. Each record holds one (percentile, scenario[, duration]) and the
``Values`` / ``Changes`` / ``Scores`` arrays are years x columns; ``ColName``
says what the columns are (months, return periods, one value ...).

``ci_response_to_climate_data`` turns that into the same Data / Score / Change
datasets that ``POST /api/v3/app`` returns. It is generic: no variable is named
in the code. Every ``ColName`` becomes a dimension (``Cols`` its values), ``Hrs``
becomes an ``hrs`` dimension when a variable has durations, and nothing is
filtered out except what was not asked for (variables, scenarios, years). The
report engines then pick what the report needs (ari 100, hrs 24 ...), exactly
as they do with the API's datasets.

The only link to the API's schema is by name: CI names that differ from the
API's go in ``DIM_NAMES`` (columns) and ``VARIABLE_NAMES`` (variables).

CI data request versions are kept apart (CLIMATE_DATA_CI_VERSION, "v1" or
"v2"): each has its own bundled response, its own fetch function and its own
entry point (``get_ci_v1_climate_data`` / ``get_ci_v2_climate_data``), so one can
change without touching the other. Both share the conversion while the output
format stays the same. The fetch functions read a local JSON file for now; calling
CI directly only has to replace them.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr

from report_worker.climate_data import ClimateData, ClimateDataError, _clean
from report_worker.config import WorkerSettings

logger = logging.getLogger(__name__)

# CI ColName (lower case) -> API dimension; other names are used lower-cased as they
# are. None: a single column, no dimension.
DIM_NAMES: dict[str, str | None] = {"month": "month", "ari": "ari", "value": None}
# API variable name -> CI varId, where they differ.
VARIABLE_NAMES: dict[str, str] = {}

# Bundled responses (report_worker/data); CLIMATE_DATA_CI_FILE may name one of these.
DATA_DIR = Path(__file__).parent / "data"
# The bundled response of each CI data request version (Hamilton, 12 variables).
CI_SAMPLE_FILES: dict[str, str] = {"v1": "ci_v1_12v_sample.json", "v2": "ci_v2_12v_sample.json"}


def resolve_ci_file(name: str) -> Path:
    path = Path(name)
    if path.is_file():
        return path
    bundled = DATA_DIR / name
    if bundled.is_file():
        return bundled
    raise ClimateDataError(f"CI response file not found: {name}")


def ci_version(settings: WorkerSettings) -> str:
    """The CI data request version to use; v1 when only a file is set (as before versions)."""
    version = (settings.climate_data_ci_version or "v1").strip().lower()
    if version not in CI_SAMPLE_FILES:
        raise ClimateDataError(f"Unknown CLIMATE_DATA_CI_VERSION {version!r}; use one of {list(CI_SAMPLE_FILES)}")
    return version


def _read_response(settings: WorkerSettings, version: str) -> tuple[dict[str, Any], Path]:
    path = resolve_ci_file(settings.climate_data_ci_file or CI_SAMPLE_FILES[version])
    logger.warning("CI data request %s: reports use the response in %s", version, path)
    with path.open(encoding="utf-8") as fh:
        return json.load(fh), path


def fetch_ci_v1_response(settings: WorkerSettings, sites, ssps, years, variables) -> tuple[dict[str, Any], Path]:
    """The raw CI v1 data request response for these sites.

    Reads the v1 sample (or CLIMATE_DATA_CI_FILE) for now; the arguments are what
    a real CI call will need (assets, scenarios, years, varIds).
    """
    return _read_response(settings, "v1")


def fetch_ci_v2_response(settings: WorkerSettings, sites, ssps, years, variables) -> tuple[dict[str, Any], Path]:
    """The raw CI v2 data request response for these sites (see fetch_ci_v1_response)."""
    return _read_response(settings, "v2")


def _dim(record: dict[str, Any]) -> str | None:
    name = str(record.get("ColName", "")).strip().lower()
    if not name:
        raise ClimateDataError("Record without ColName")
    return DIM_NAMES.get(name, name)


def _coord(value: Any) -> Any:
    """Column labels as numbers where they are numbers ("100" -> 100), as the API has them."""
    for cast in (int, float):
        try:
            return cast(value)
        except (TypeError, ValueError):
            pass
    return value


def _variable(records: list[dict[str, Any]], ssps: list[int], years: list[int]):
    """data, change and score DataArrays for one variable (point dim not added yet)."""
    dim = _dim(records[0])
    if any(_dim(r) != dim for r in records):
        raise ClimateDataError("Records with different ColName")
    cols: list[Any] = []
    for r in records:
        cols += [c for c in map(_coord, r["Cols"]) if c not in cols]
    hrs = sorted({int(r["Hrs"]) for r in records if r.get("Hrs") is not None})
    pths = sorted({float(r["Pth"]) for r in records})
    # Scores with one entry per column follow the column dim; one score a year
    # (monthly variables) does not, as in the API.
    score_by_col = dim is not None and any(len(r["Scores"][0]) == len(r["Cols"]) > 1 for r in records)

    def empty(with_col: bool) -> xr.DataArray:
        coords: dict[str, list] = {}
        if hrs:
            coords["hrs"] = hrs
        if dim is not None and with_col:
            coords[dim] = cols
        coords.update(pth=pths, ssp=ssps, year=years)
        shape = [len(v) for v in coords.values()]
        return xr.DataArray(np.full(shape, np.nan), coords=coords, dims=list(coords))

    data, change, score = empty(True), empty(True), empty(score_by_col)
    for r in records:
        rcols = [_coord(c) for c in r["Cols"]]
        # A record without Ssp (only the baseline year) applies to every scenario.
        rssps = [int(r["Ssp"])] if r.get("Ssp") is not None else ssps
        for yi, year in enumerate(int(y) for y in r["Years"]):
            if year not in years:
                continue
            for ssp in rssps:
                if ssp not in ssps:
                    continue
                at = {"pth": float(r["Pth"]), "ssp": ssp, "year": year}
                if hrs:
                    at["hrs"] = int(r["Hrs"])
                for target, values, by_col in (
                    (data, r["Values"], True),
                    (change, r["Changes"], True),
                    (score, r["Scores"], score_by_col),
                ):
                    row = np.asarray(values[yi], dtype=float)
                    if dim is not None and by_col:
                        target.loc[{**at, dim: rcols}] = row
                    else:
                        target.loc[at] = row[0]
    first = records[0]
    data.attrs["units"] = first.get("Units", "")
    change.attrs["units"] = first.get("ChangeUnits", "")
    score.attrs["units"] = first.get("ScoreUnits", "")
    return data, change, score


def ci_response_to_climate_data(
    response: dict[str, Any], n_sites: int, ssps, years, variables, source: str = "CI data request"
) -> ClimateData:
    """Data / Score / Change datasets, shaped like the /api/v3/app ones, from a CI response.

    The response has one body per request ID. One body is used for every site
    (a single-asset request); otherwise there must be one body per site, in order.
    """
    bodies = list(response.values())
    if len(bodies) == 1:
        if n_sites > 1:
            logger.warning("CI response holds one asset; using it for all %d sites", n_sites)
        bodies = bodies * n_sites
    elif len(bodies) != n_sites:
        raise ClimateDataError(f"CI response holds {len(bodies)} assets for {n_sites} sites")

    # Only the scenarios and years both requested and present in the response.
    found_ssps, found_years = set(), set()
    for body in bodies:
        for records in body.values():
            for r in records:
                if r.get("Ssp") is not None:
                    found_ssps.add(int(r["Ssp"]))
                found_years.update(int(y) for y in r["Years"])
    use_ssps = [int(s) for s in ssps if int(s) in found_ssps]
    use_years = [int(y) for y in years if int(y) in found_years]
    if not use_ssps or not use_years:
        raise ClimateDataError("CI response has none of the requested scenarios or years")

    kinds: dict[str, list[xr.Dataset]] = {"data": [], "change": [], "score": []}
    for point, body in enumerate(bodies):
        per_kind: dict[str, dict[str, xr.DataArray]] = {"data": {}, "change": {}, "score": {}}
        for name in variables:
            records = body.get(VARIABLE_NAMES.get(name, name))
            if not records:
                continue
            try:
                arrays = _variable(records, use_ssps, use_years)
            except ClimateDataError as exc:
                logger.warning("CI variable %s skipped: %s", name, exc)
                continue
            for kind, da in zip(("data", "change", "score"), arrays):
                per_kind[kind][name] = da.expand_dims(point=[point])
        for kind, dvars in per_kind.items():
            kinds[kind].append(xr.Dataset(dvars, attrs={"Source": source}))
    missing = [v for v in variables if v not in kinds["data"][0].data_vars]
    if missing:
        logger.warning("CI response has no data for %s; those report sections are left out", ", ".join(missing))
    if not kinds["data"][0].data_vars:
        raise ClimateDataError("CI response has none of the requested variables")
    return ClimateData(
        data=_clean(xr.concat(kinds["data"], dim="point")),
        score=_clean(xr.concat(kinds["score"], dim="point")),
        change=_clean(xr.concat(kinds["change"], dim="point")),
        source=source,
    )


def get_ci_v1_climate_data(settings: WorkerSettings, sites, ssps, years, variables) -> ClimateData:
    response, path = fetch_ci_v1_response(settings, sites, ssps, years, variables)
    return ci_response_to_climate_data(
        response, len(sites), ssps, years, variables, source=f"CI data request v1 ({path.name})"
    )


def get_ci_v2_climate_data(settings: WorkerSettings, sites, ssps, years, variables) -> ClimateData:
    # v2 marks missing scores with -9999 too (e.g. Monthly_Mean_Precipitation);
    # they become NaN and the reports show -N/A-.
    response, path = fetch_ci_v2_response(settings, sites, ssps, years, variables)
    return ci_response_to_climate_data(
        response, len(sites), ssps, years, variables, source=f"CI data request v2 ({path.name})"
    )


CI_VERSIONS = {"v1": get_ci_v1_climate_data, "v2": get_ci_v2_climate_data}


def get_ci_climate_data(settings: WorkerSettings, sites, ssps, years, variables) -> ClimateData:
    """Climate data from the CI data request version in CLIMATE_DATA_CI_VERSION."""
    return CI_VERSIONS[ci_version(settings)](settings, sites, ssps, years, variables)
