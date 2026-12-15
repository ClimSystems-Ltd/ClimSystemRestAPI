"""Report engine: the Physical Risk Report (counterpart of the old engine's
Report_engine.py, CSRD_Climate_Indicators_Analysis).

Two parts:

1. Analysis - the numbers for one site.

   Every cell is "median (5th, 95th percentile)". Tables show the baseline value
   and, for each future year and scenario, the change from the baseline:

   - annual indicators: the change comes from the Change dataset (its units);
   - monthly indicators: annual and seasonal values are sums (precipitation) or
     means (temperature, humidity) of the months; their change is a difference
     for temperature-like indicators and a percentage otherwise.

2. Generation - one PDF per site plus two summary PDFs per request
   (HTML templates in assets/, rendered with WeasyPrint).

Helpers (section workbook, charts, maps) are in jpkg.py.
"""

from __future__ import annotations

import base64
import datetime as dt
import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import xarray as xr
from jinja2 import Environment, FileSystemLoader, select_autoescape

from report_worker.climate_data import ARI, HRS, MONTH_ABBR, NSCORE, ClimateData
from report_worker.config import WorkerSettings
from report_worker.engine.jpkg import (
    ASSETS,
    render_series,
    satellite_map,
    section_blocks,
    section_items,
)

logger = logging.getLogger(__name__)


# ============================================================================
# 1. Analysis
# ============================================================================

PERCENTILES = (5, 50, 95)

# Indicators of the Physical Risk Report, in the order of the old UI
# (CSRD_CRS_main.py, physical_risk_vns).
PHYSICAL_RISK_VARIABLES = [
    "Cooling_Degree_Days",
    "Extreme_Precipitation",
    "Maximum_Temperature_Days_Higher_35degC",
    "Extreme_Water_Level",
    "Extreme_Wind_Speed",
    "Air_Heatwave_Days",
    "Heating_Degree_Days",
    "KBDI_Fire_Risk",
    "Mean_Sea_Level_Rise",
    "Monthly_Mean_Precipitation",
    "Monthly_Mean_Temperature",
    "Monthly_Relative_Humidity",
]

SEASONS = {
    "DJF": ["Dec", "Jan", "Feb"],
    "MAM": ["Mar", "Apr", "May"],
    "JJA": ["Jun", "Jul", "Aug"],
    "SON": ["Sep", "Oct", "Nov"],
}

# Monthly indicators whose annual / seasonal value is a sum rather than a mean.
ACCUMULATE = {"Monthly Mean Precipitation", "Monthly Mean Snowfall", "Monthly Mean Runoff"}
# Indicators whose change is a difference rather than a percentage.
ANOMALY = {
    "Monthly Mean Temperature",
    "Monthly Maximum Temperature",
    "Monthly Minimum Temperature",
    "Monthly Relative Humidity",
}

SHORT_NAMES = {
    "Maximum Temperature Days Higher 35degC": "Days Tmax > 35°C",
    "Maximum Temperature Days Higher 40degC": "Days Tmax > 40°C",
}


def ssp_label(ssp: int) -> str:
    s = str(int(ssp))
    return f"SSP{s[0]}-{s[1]}.{s[2:]}" if len(s) >= 3 else f"SSP{s}"


def _num(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return math.nan
    return x


def fmt_range(p50, p5, p95, digits: int = 2) -> str:
    """'1.20 (1.00, 1.50)'; a single number when the three agree."""
    vals = [_num(p50), _num(p5), _num(p95)]
    if any(math.isnan(v) for v in vals):
        return "-N/A-"
    text = [f"{v:.{digits}f}" for v in vals]
    if len(set(text)) == 1:
        return text[0]
    return f"{text[0]} ({text[1]}, {text[2]})"


def fmt_score(p50, p5, p95) -> str:
    vals = [_num(p50), _num(p5), _num(p95)]
    if any(math.isnan(v) for v in vals) or vals[0] <= 0:
        return "-N/A-"

    def one(v: float) -> str:
        return f"{v:.0f}" if float(v).is_integer() else f"{v:.1f}"

    text = [one(v) for v in vals]
    if len(set(text)) == 1:
        return text[0]
    return f"{text[0]} ({text[1]},{text[2]})"


@dataclass
class Cell:
    text: str
    level: int | None = None  # risk level 1..10 for score cells


@dataclass
class Table:
    caption: str
    header: list[str]
    rows: list[list[Cell | str]]
    kind: str = "data"  # data | score


@dataclass
class Series:
    """p5 / p50 / p95 values: {label: {group: (p5, p50, p95)}} for a grouped bar chart."""

    title: str
    xlabel: str
    ylabel: str
    groups: list[str]
    values: dict[str, dict[str, tuple[float, float, float]]]
    kind: str = "projection"  # projection | change


@dataclass
class Indicator:
    key: str
    name: str
    units: str
    change_units: str
    monthly: bool
    tables: list[Table] = field(default_factory=list)
    charts: list[Series] = field(default_factory=list)
    chart_caption: str = ""
    score_table: Table | None = None
    score_row: list[Cell] = field(default_factory=list)
    summary_row: list[str] = field(default_factory=list)


@dataclass
class SiteAnalysis:
    years: list[str]
    baseline: str
    future_years: list[str]
    ssps: list[int]
    indicators: list[Indicator]
    score_header: list[str]
    information: list[tuple[str, str]]


def _select(da: xr.DataArray) -> xr.DataArray:
    if "ari" in da.dims:
        da = da.sel(ari=ARI) if ARI in da["ari"].values else da.isel(ari=0)
    if "hrs" in da.dims:
        da = da.sel(hrs=HRS) if HRS in da["hrs"].values else da.isel(hrs=0)
    if "cat" in da.dims:
        da = da.sum("cat", skipna=True, keep_attrs=True)
    return da


def _pth(da: xr.DataArray, pth: int) -> xr.DataArray:
    return da.sel(pth=pth, method="nearest")


def _site_information(info: dict) -> list[tuple[str, str]]:
    """Index sections ('Climate Zone', 'Elevation' ...) and their text lines."""
    out: list[tuple[str, str]] = []
    if not info:
        return out

    def first(key):
        value = info.get(key)
        return next(iter(value.values())) if isinstance(value, dict) and value else None

    try:
        elev = info.get("Elevation")
        if isinstance(elev, dict) and elev:
            unit, value = next(iter(elev.items()))
            out.append(("Elevation", f"{value} {unit}"))
        kg = first("KG_Climate_Classification")
        if isinstance(kg, dict):
            for line in kg.get("metric", [])[1:]:
                out.append(("Climate Zone", str(line)))
        for line in first("Earthquake_Intensity") or []:
            out.append(("Earthquake", str(line)))
        for line in (first("Cyclone_Intensity") or []) + (first("Cyclone_Frequency") or []):
            out.append(("Cyclone", str(line)))
        for line in first("Tsunami_Maximum_Inundation_Height") or []:
            out.append(("Tsunami", str(line)))
    except (AttributeError, TypeError, ValueError):
        return out
    return out


def analyse_site(
    data: xr.Dataset,
    score: xr.Dataset,
    change: xr.Dataset,
    point: int,
    ssps: list[int],
    years: list[int],
    information: dict | None = None,
) -> SiteAnalysis:
    available_years = [int(y) for y in data["year"].values]
    use_years = [y for y in years if y in available_years] or available_years
    baseline = use_years[0]
    future = use_years[1:]
    available_ssps = [int(s) for s in data["ssp"].values]
    use_ssps = [s for s in ssps if s in available_ssps] or available_ssps

    by = str(baseline)
    fut = [str(y) for y in future]
    score_header = ["Baseline"] + [f"{ssp_label(s)} {y}" for s in use_ssps for y in fut]

    indicators: list[Indicator] = []
    for key in data.data_vars:
        name = key.replace("_", " ")
        da = _select(data[key]).sel(point=point, year=use_years)
        if da.isnull().all() or bool((da.fillna(0) == 0).all()):
            continue  # no data for this site (the old engine skipped all-zero indicators)
        ch = _select(change[key]).sel(point=point, year=use_years) if key in change else None
        units = str(data[key].attrs.get("units", ""))
        change_units = str(change[key].attrs.get("units", "")) if key in change else ""
        monthly = "month" in da.dims
        ind = Indicator(key=key, name=name, units=units, change_units=change_units, monthly=monthly)
        short = SHORT_NAMES.get(name, name)

        if monthly:
            _monthly(ind, da, ch, use_ssps, baseline, future, short)
        else:
            _annual(ind, da, ch, use_ssps, baseline, future, short)

        if key in score:
            sc = _select(score[key]).sel(point=point, year=use_years)
            row = []
            base = [float(_pth(sc, p).sel(ssp=use_ssps[0], year=baseline)) for p in PERCENTILES]
            row.append(_score_cell(base))
            for s in use_ssps:
                for y in future:
                    vals = [float(_pth(sc, p).sel(ssp=s, year=y)) for p in PERCENTILES]
                    row.append(_score_cell(vals))
            ind.score_row = row
            ind.score_table = Table(
                caption=f"Table: Risk Scores (1-{NSCORE} levels)",
                header=["", *score_header],
                rows=[["Risk Score", *row]],
                kind="score",
            )
        indicators.append(ind)

    return SiteAnalysis(
        years=[str(y) for y in use_years],
        baseline=by,
        future_years=fut,
        ssps=use_ssps,
        indicators=indicators,
        score_header=score_header,
        information=_site_information(information or {}),
    )


def _score_cell(vals: list[float]) -> Cell:
    p5, p50, p95 = vals
    text = fmt_score(p50, p5, p95)
    level = None if text == "-N/A-" else round(min(max(p50, 1), NSCORE))
    return Cell(text=text, level=level)


def _triple(da: xr.DataArray, **sel) -> tuple[float, float, float]:
    return tuple(float(_pth(da, p).sel(**sel)) for p in PERCENTILES)  # type: ignore[return-value]


def _annual(ind: Indicator, da, ch, ssps, baseline, future, short) -> None:
    header = ["Year", *[ssp_label(s) for s in ssps]]
    base = _triple(da, ssp=ssps[0], year=baseline)
    rows: list[list[Cell | str]] = [["Baseline", Cell(fmt_range(base[1], base[0], base[2]))]]
    summary = [fmt_range(base[1], base[0], base[2])]
    for y in future:
        row: list[Cell | str] = [str(y)]
        for s in ssps:
            c = _triple(ch, ssp=s, year=y) if ch is not None else (math.nan,) * 3
            row.append(Cell(fmt_range(c[1], c[0], c[2])))
        rows.append(row)
    for s in ssps:
        for y in future:
            c = _triple(ch, ssp=s, year=y) if ch is not None else (math.nan,) * 3
            summary.append(fmt_range(c[1], c[0], c[2]))
    ind.summary_row = summary
    ind.tables.append(
        Table(
            caption=f"Table: {ind.name} Baseline ({ind.units}) and Future Changes ({ind.change_units})",
            header=header,
            rows=rows,
        )
    )
    groups = [str(baseline), *[str(y) for y in future]]
    projections = {ssp_label(s): {str(y): _triple(da, ssp=s, year=y) for y in [baseline, *future]} for s in ssps}
    changes = (
        {ssp_label(s): {str(y): _triple(ch, ssp=s, year=y) for y in future} for s in ssps} if ch is not None else {}
    )
    ind.charts.append(Series(f"{short} Projections", "Years", f"{short} ({ind.units})", groups, projections))
    if changes:
        ind.charts.append(
            Series(f"{short} Changes", "Years", f"Changes ({ind.change_units})", groups[1:], changes, kind="change")
        )
    ind.chart_caption = (
        f"Figure: {ind.name} Baseline, Projections ({ind.units}) and Future Changes ({ind.change_units})."
    )


def _aggregate(values: np.ndarray, accumulate: bool) -> float:
    return float(np.nansum(values) if accumulate else np.nanmean(values))


def _change(future: float, base: float, anomaly: bool) -> float:
    if anomaly:
        return future - base
    if base == 0 or math.isnan(base):
        return math.nan
    return future / base * 100 - 100


def _monthly(ind: Indicator, da, ch, ssps, baseline, future, short) -> None:
    accumulate = ind.name in ACCUMULATE
    anomaly = ind.name in ANOMALY
    period_units = ind.units if anomaly else "%"
    months = [m for m in MONTH_ABBR if m in [str(v) for v in da["month"].values]]

    def period_value(ssp, year, pth, members) -> float:
        vals = _pth(da, pth).sel(ssp=ssp, year=year, month=members).values
        return _aggregate(vals, accumulate)

    def period_table(title_name: str, label: str, periods: dict[str, list[str]]) -> tuple[Table, list[str]]:
        header = [label, "Baseline", *[f"{ssp_label(s)} {y}" for s in ssps for y in future]]
        rows: list[list[Cell | str]] = []
        first_row: list[str] = []
        for pname, members in periods.items():
            base = [period_value(ssps[0], baseline, p, members) for p in PERCENTILES]
            row: list[Cell | str] = [pname, Cell(fmt_range(base[1], base[0], base[2]))]
            texts = [fmt_range(base[1], base[0], base[2])]
            for s in ssps:
                for y in future:
                    c = [
                        _change(period_value(s, y, p, members), period_value(s, baseline, p, members), anomaly)
                        for p in PERCENTILES
                    ]
                    cell = fmt_range(c[1], c[0], c[2])
                    row.append(Cell(cell))
                    texts.append(cell)
            rows.append(row)
            if not first_row:
                first_row = texts
        caption = f"Table: {title_name} Baseline ({ind.units}) and Future Changes ({period_units})"
        return Table(caption=caption, header=header, rows=rows), first_row

    annual_name = ind.name.replace("Monthly", "Annual")
    annual, summary = period_table(annual_name, "Period", {"Annual": months})
    seasonal, _ = period_table(ind.name.replace("Monthly", "Seasonal"), "Season", SEASONS)
    ind.tables += [annual, seasonal]
    ind.summary_row = summary

    # Monthly changes come from the Change dataset, as in the old engine.
    if ch is not None:
        header = ["Month", "Baseline", *[f"{ssp_label(s)} {y}" for s in ssps for y in future]]
        rows: list[list[Cell | str]] = []
        for m in months:
            base = _triple(da, ssp=ssps[0], year=baseline, month=m)
            row: list[Cell | str] = [m, Cell(fmt_range(base[1], base[0], base[2]))]
            for s in ssps:
                for y in future:
                    c = _triple(ch, ssp=s, year=y, month=m)
                    row.append(Cell(fmt_range(c[1], c[0], c[2])))
            rows.append(row)
        ind.tables.append(
            Table(
                caption=f"Table: {ind.name} Baseline ({ind.units}) and Future Changes ({ind.change_units})",
                header=header,
                rows=rows,
            )
        )

    annual_values = {
        ssp_label(s): {str(y): tuple(period_value(s, y, p, months) for p in PERCENTILES) for y in [baseline, *future]}
        for s in ssps
    }
    ind.charts.append(
        Series(
            f"{SHORT_NAMES.get(annual_name, annual_name)} Projections",
            "Years",
            f"{annual_name} ({ind.units})",
            [str(baseline), *[str(y) for y in future]],
            annual_values,
        )
    )
    for y in future:
        values = {"Baseline": {m: _triple(da, ssp=ssps[0], year=baseline, month=m) for m in months}}
        for s in ssps:
            values[ssp_label(s)] = {m: _triple(da, ssp=s, year=y, month=m) for m in months}
        ind.charts.append(Series(f"{short} Projections {y}", "Months", f"{short} ({ind.units})", months, values))
    ind.chart_caption = f"Figure: {ind.name} Baseline, Projections ({ind.units}) and Future Changes ({period_units})."


# ============================================================================
# 2. Generation
# ============================================================================

REPORT_NAME = "Physical_Risk_Report"
INDEX_SECTIONS = ["Climate Zone", "Elevation", "Earthquake", "Tsunami", "Cyclone"]

_env = Environment(
    loader=FileSystemLoader(str(ASSETS)),
    autoescape=select_autoescape(["html", "j2"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def _data_uri(name: str) -> str:
    return "data:image/png;base64," + base64.b64encode((ASSETS / name).read_bytes()).decode("ascii")


@dataclass
class _Section:
    title: str
    blocks: list
    indicator: Indicator | None = None
    charts: list[str] | None = None
    lines: list[str] | None = None


_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(text: str, limit: int = 30) -> str:
    text = _UNSAFE.sub("_", text).strip().replace(" ", "_")
    return text[:limit] or "site"


def required_variables(job: dict) -> list[str]:
    return list(PHYSICAL_RISK_VARIABLES)


def _write_pdf(html: str, path: Path) -> None:
    from weasyprint import HTML

    HTML(string=html, base_url=str(ASSETS)).write_pdf(str(path))


def render_site_html(
    site: dict,
    analysis: SiteAnalysis,
    maps: list[str],
    report_date: dt.date,
) -> str:
    building_type = site["properties"]["building_type"]
    items = section_items(building_type)

    index_sections = []
    info_lines: dict[str, list[str]] = {}
    for key, line in analysis.information:
        info_lines.setdefault(key, []).append(line)
    for key in INDEX_SECTIONS:
        if key in info_lines:
            index_sections.append(
                _Section(title=key, blocks=section_blocks(key, items.get(key)) or [], lines=info_lines[key])
            )
    for s in index_sections:
        if not any(kind == "index" for kind, _ in s.blocks):
            s.blocks.append(("index", None))

    indicator_sections = []
    for ind in analysis.indicators:
        blocks = section_blocks(ind.name, items.get(ind.name))
        if not any(kind == "score" for kind, _ in blocks):
            blocks.append(("score", None))
        if not any(kind == "data" for kind, _ in blocks):
            blocks.insert(1, ("data", None))
        title = next((v for k, v in blocks if k == "heading"), ind.name)
        indicator_sections.append(
            _Section(title=title, blocks=blocks, indicator=ind, charts=[render_series(c) for c in ind.charts])
        )

    score_summary = Table(
        caption="Table: Climate Risk Score for the Baseline period and future risk score (1-10 levels)",
        header=["", *analysis.score_header],
        rows=[[ind.name, *ind.score_row] for ind in analysis.indicators if ind.score_row],
        kind="score",
    )

    return _env.get_template("report.html.j2").render(
        css=(ASSETS / "style.css").read_text(),
        site=site,
        building_type=building_type,
        maps=maps,
        report_date=report_date.strftime("%d/%m/%Y"),
        report_year=report_date.year,
        analysis=analysis,
        scenario_labels=[ssp_label(s) for s in analysis.ssps],
        sections=index_sections + indicator_sections,
        index_sections=index_sections,
        indicator_sections=indicator_sections,
        score_summary=score_summary,
        images={
            "logo": _data_uri("logo.png"),
            "percentiles": _data_uri("percentiles.png"),
            "score_scale": _data_uri("score_scale.png"),
        },
    )


def _summary_html(title: str, tables: list[Table], sites: int, baseline: str, report_date: dt.date) -> str:
    return _env.get_template("summary.html.j2").render(
        css=(ASSETS / "style.css").read_text(),
        title=title,
        tables=tables,
        sites=sites,
        baseline=baseline,
        report_date=report_date.strftime("%d/%m/%Y"),
    )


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


def generate_word(job: dict, climate: ClimateData, work: Path) -> list[Path]:
    """Run the original website engine (engine/word/report_engine.py) unchanged:
    it reads the netCDF files in ``work`` and saves the .docx reports next to them."""
    from report_worker.engine.word import report_engine as word_engine

    info = word_inputs(job, climate, work)
    years = job.get("options", {}).get("years", [2005, 2030, 2050, 2070])
    result = word_engine.report_engine(REPORT_NAME, str(work), info, years, None)
    if isinstance(result, dict):
        raise RuntimeError(f"Word report engine: {result.get('INFO', result)}")
    return sorted(work.glob("*.docx"))


def generate(
    job: dict,
    climate: ClimateData,
    out_dir: Path,
    settings: WorkerSettings,
    on_site_done: Callable[[int], None] | None = None,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    options = job.get("options", {})
    ssps = options.get("ssp", [126, 245, 585])
    years = options.get("years", [2005, 2030, 2050, 2070])
    today = dt.date.today()
    files: list[Path] = []
    data_rows: dict[str, list[list[str]]] = {}
    score_rows: dict[str, list[list]] = {}
    header: list[str] = []
    baseline = ""
    units: dict[str, str] = {}

    for n, site in enumerate(job["sites"]):
        point = n if climate.data.sizes.get("point", 1) > n else 0
        analysis = analyse_site(
            climate.data,
            climate.score,
            climate.change,
            point=int(climate.data["point"].values[point]),
            ssps=ssps,
            years=years,
            information=climate.information.get(point),
        )
        header, baseline = analysis.score_header, analysis.baseline
        maps = []
        if settings.report_basemaps:
            maps = [m for m in (satellite_map(site["lat"], site["lon"], z) for z in (11, 17)) if m]

        html = render_site_html(site, analysis, maps, today)
        building_type = site["properties"]["building_type"]
        name = f"SN{n + 1:02d}_{safe_filename(site['name'])}...{REPORT_NAME}.{safe_filename(building_type, 40)}.pdf"
        path = out_dir / name
        _write_pdf(html, path)
        files.append(path)
        logger.info("Site %d/%d done: %s", n + 1, len(job["sites"]), name)

        label = f"{n + 1}. {site['name']}"
        for ind in analysis.indicators:
            units[ind.name] = ind.units
            data_rows.setdefault(ind.name, []).append([label, *ind.summary_row])
            if ind.score_row:
                score_rows.setdefault(ind.name, []).append([label, *ind.score_row])
        if on_site_done:
            on_site_done(n + 1)

    if header:
        data_tables = [
            Table(
                caption=f"Table: Annual {name.replace('Monthly ', '')} Baseline ({units[name]}) and Future Changes Summary",
                header=["Site", *header],
                rows=rows,
            )
            for name, rows in data_rows.items()
        ]
        score_tables = [
            Table(
                caption=f"Table: Annual {name.replace('Monthly ', '')} Score (1-10) Summary",
                header=["Site", *header],
                rows=rows,
                kind="score",
            )
            for name, rows in score_rows.items()
        ]
        for title, tables, fname in (
            ("Summary Data Tables", data_tables, "Summary_Data_Tables.pdf"),
            ("Summary Score Tables", score_tables, "Summary_Score_Tables.pdf"),
        ):
            path = out_dir / fname
            _write_pdf(_summary_html(title, tables, len(job["sites"]), baseline, today), path)
            files.append(path)

    if settings.report_word:
        docx = generate_word(job, climate, out_dir.parent / "word")
        logger.info("Word reports: %d files", len(docx))
        files.extend(docx)
    return files
