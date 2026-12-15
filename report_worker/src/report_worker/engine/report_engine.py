"""Report engine: the Physical Risk Report (counterpart of the old engine's
Report_engine.py, CSRD_Climate_Indicators_Analysis).

The analysis: the numbers for one site. The PDF and Word reports are written
by pdf_generator.py and docx_generator.py.

Every cell is "median (5th, 95th percentile)". Tables show the baseline value
and, for each future year and scenario, the change from the baseline:

- annual indicators: the change comes from the Change dataset (its units);
- monthly indicators: annual and seasonal values are sums (precipitation) or
  means (temperature, humidity) of the months; their change is a difference
  for temperature-like indicators and a percentage otherwise.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

import numpy as np
import xarray as xr

from report_worker.climate_data import ARI, HRS, MONTH_ABBR, NSCORE

logger = logging.getLogger(__name__)


REPORT_NAME = "Physical_Risk_Report"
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


def required_variables(job: dict) -> list[str]:
    return list(PHYSICAL_RISK_VARIABLES)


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
    # The baseline under every scenario, as the Word report shows it.
    rows: list[list[Cell | str]] = [
        ["Baseline", *[Cell(fmt_range(*_reorder(_triple(da, ssp=s, year=baseline)))) for s in ssps]]
    ]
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


def _reorder(t: tuple[float, float, float]) -> tuple[float, float, float]:
    """(p5, p50, p95) -> (p50, p5, p95), the argument order of fmt_range."""
    return t[1], t[0], t[2]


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
