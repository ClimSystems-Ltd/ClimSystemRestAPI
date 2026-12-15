"""Word (.docx) generator: the Physical Risk Report as Word files.

Runs the website's own engine (word/report_engine.py + word/jpkg.py, copied
as is) on the job's climate data: one .docx per site plus
Summary_Data_Tables.docx and Summary_Score_Tables.docx.
"""

from __future__ import annotations

from pathlib import Path

import xarray as xr

from report_worker.climate_data import ClimateData
from report_worker.engine.pdf_report_engine import REPORT_NAME  # report name shared with the PDF


def word_inputs(job: dict, climate: ClimateData, path: Path):
    """Write what the website gave its report engine: *_Data.nc, *_Score.nc and
    *_Change.nc (one point per site, Information attr) plus the site table."""
    import pandas as pd

    path.mkdir(parents=True, exist_ok=True)
    n_sites = len(job["sites"])
    size = climate.data.sizes.get("point", 1)
    points = [n if size > n else 0 for n in range(n_sites)]
    information = str({n: climate.information.get(p, {}) for n, p in enumerate(points)})

    def per_site(ds: xr.Dataset) -> xr.Dataset:
        if "point" in ds.dims:
            ds = ds.isel(point=points)
        else:
            ds = ds.expand_dims(point=n_sites)
        return ds.assign_coords(point=list(range(n_sites))).assign_attrs(Information=information)

    for kind, ds in (("Data", climate.data), ("Score", climate.score), ("Change", climate.change)):
        per_site(ds).to_netcdf(path / f"{REPORT_NAME}_{kind}.nc")

    return pd.DataFrame(
        [
            {
                "Latitude": site["lat"],
                "Longitude": site["lon"],
                "Address": site["name"],
                "Report type": site["properties"]["building_type"],
            }
            for site in job["sites"]
        ]
    )


def generate(job: dict, climate: ClimateData, work: Path) -> list[Path]:
    """Run the original website engine (engine/word/report_engine.py) unchanged:
    it reads the netCDF files in ``work`` and saves the .docx reports next to them."""
    from report_worker.engine.word import report_engine as word_engine

    info = word_inputs(job, climate, work)
    years = job.get("options", {}).get("years", [2005, 2030, 2050, 2070])
    result = word_engine.report_engine(REPORT_NAME, str(work), info, years, None)
    if isinstance(result, dict):
        raise RuntimeError(f"Word report engine: {result.get('INFO', result)}")
    return sorted(work.glob("*.docx"))
