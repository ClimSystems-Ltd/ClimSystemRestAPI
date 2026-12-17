"""PDF report engine: the analysis behind the PDF Physical Risk Report (the old
Report_engine.py rewritten; the Word report runs the original in word/).

The numbers for one site; pdf_generator.py turns them into the PDF. Its rules
come from word/jpkg.py and a test checks every table against the Word report.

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
from report_worker.engine.word import jpkg as word_rules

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


# Calculation rules come from the website engine (word/jpkg.py), so the PDF
# and the Word report always use the same ones.
SEASONS = word_rules.season_to_month
# Monthly indicators whose annual / seasonal value is a sum rather than a mean.
ACCUMULATE = set(word_rules.accumulate_vns)
# Indicators whose change is a difference rather than a percentage.
ANOMALY = set(word_rules.anomaly_vns)
# Short names in chart titles.
SHORT_NAMES = word_rules.vn_abbr


def ssp_label(ssp: int) -> str:
    s = str(int(ssp))
    return f"SSP{s[0]}-{s[1]}.{s[2:]}" if len(s) >= 3 else f"SSP{s}"


def _num(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return math.nan
    return x


def fmt_range(p50, p5, p95, digits: int = 2, collapse: bool = False) -> str:
    """'1.20 (1.00, 1.50)'. collapse: a single number when the three agree - the Word
    report does that only for the Baseline (dropDuplicates_floatString)."""
    vals = [_num(p50), _num(p5), _num(p95)]
    if any(math.isnan(v) for v in vals):
        return "-N/A-"
    text = [f"{v:.{digits}f}" for v in vals]
    if collapse and len(set(text)) == 1:
        return text[0]
    return f"{text[0]} ({text[1]}, {text[2]})"


def fmt_score(p50, p5, p95, collapse: bool = False) -> str:
    """Format as "4 (2,5)". collapse: a single number when all three are equal - the Word
    report does that only in the Baseline column (dropDuplicates_floatString)."""
    # As word/jpkg.py score_format: missing is 0; then "0" / "0 (0,0)" cells read -N/A-.
    vals = [0.0 if math.isnan(v) else v for v in (_num(p50), _num(p5), _num(p95))]

    def one(v: float) -> str:
        return f"{v:.0f}" if float(v).is_integer() else f"{v:.1f}"

    text = [one(v) for v in vals]
    out = text[0] if collapse and len(set(text)) == 1 else f"{text[0]} ({text[1]},{text[2]})"
    return "-N/A-" if out in ("0", "0 (0,0)") else out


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
class DataGroup:
    """One table, its charts and the figure caption, in the Word report's order."""

    table: Table
    charts: list[Series] = field(default_factory=list)
    caption: str = ""


@dataclass
class Indicator:
    key: str
    name: str
    units: str
    change_units: str
    monthly: bool
    # Annual indicators: one group. Monthly ones: annual, seasonal, monthly.
    groups: list[DataGroup] = field(default_factory=list)
    score_table: Table | None = None
    score_row: list[Cell] = field(default_factory=list)
    summary_row: list[str] = field(default_factory=list)
    # False when the site's values are all zero (or missing): no report section.
    has_data: bool = True

    @property
    def tables(self) -> list[Table]:
        return [g.table for g in self.groups]


@dataclass
class SiteAnalysis:
    years: list[str]
    baseline: str
    future_years: list[str]
    ssps: list[int]
    # Indicators with data for the site: a report section each.
    indicators: list[Indicator]
    score_header: list[str]
    information: list[tuple[str, str]]
    # Every indicator, with data or not: the summary tables list them all, as the
    # Word report does (all-zero / missing ones read 0.00 and -N/A-).
    all_indicators: list[Indicator] = field(default_factory=list)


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
    # The Word engine reads the datasets with fillna(0): missing values count as 0.
    data, score, change = data.fillna(0), score.fillna(0), change.fillna(0)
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
        ch = _select(change[key]).sel(point=point, year=use_years) if key in change else None
        units = str(data[key].attrs.get("units", ""))
        change_units = str(change[key].attrs.get("units", "")) if key in change else ""
        monthly = "month" in da.dims
        ind = Indicator(
            key=key,
            name=name,
            units=units,
            change_units=change_units,
            monthly=monthly,
            # As word/report_engine.py: a section only when the median is not all zero
            # (a non-zero 5th / 95th alone does not count).
            has_data=bool((da.sel(pth=50, ssp=use_ssps) != 0).any()),
        )
        short = SHORT_NAMES.get(name, name)

        if monthly:
            _monthly(ind, da, ch, use_ssps, baseline, future, short)
        else:
            _annual(ind, da, ch, use_ssps, baseline, future, short)

        if key in score:
            sc = _select(score[key]).sel(point=point, year=use_years)
            row = []
            base = [float(_pth(sc, p).sel(ssp=use_ssps[0], year=baseline)) for p in PERCENTILES]
            row.append(_score_cell(base, baseline=True))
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
        indicators=[i for i in indicators if i.has_data],  # the old engine skipped all-zero indicators
        all_indicators=indicators,
        score_header=score_header,
        information=_site_information(information or {}),
    )


def _score_cell(vals: list[float], baseline: bool = False) -> Cell:
    p5, p50, p95 = vals
    text = fmt_score(p50, p5, p95, collapse=baseline)
    level = None if text == "-N/A-" else round(min(max(p50, 1), NSCORE))
    return Cell(text=text, level=level)


def _triple(da: xr.DataArray, **sel) -> tuple[float, float, float]:
    return tuple(float(_pth(da, p).sel(**sel)) for p in PERCENTILES)  # type: ignore[return-value]


def _annual(ind: Indicator, da, ch, ssps, baseline, future, short) -> None:
    table, summary = _year_table(
        f"Table: {ind.name} Baseline ({ind.units}) and Future Changes ({ind.change_units})",
        ssps,
        future,
        base=lambda s: _triple(da, ssp=s, year=baseline),
        change=lambda s, y: _triple(ch, ssp=s, year=y) if ch is not None else (math.nan,) * 3,
    )
    ind.summary_row = summary
    projections = {
        ssp_label(s): {
            ("Baseline" if y == baseline else str(y)): _triple(da, ssp=s, year=y) for y in [baseline, *future]
        }
        for s in ssps
    }
    changes = (
        {ssp_label(s): {str(y): _triple(ch, ssp=s, year=y) for y in future} for s in ssps} if ch is not None else {}
    )
    ind.groups.append(
        DataGroup(
            table,
            _chart_pair(
                short, "Years", ind.units, ind.change_units, ["Baseline", *map(str, future)], projections, changes
            ),
            f"Figure: {ind.name} Baseline, Projections ({ind.units}) and Future Changes ({ind.change_units}).",
        )
    )


def _year_table(caption, ssps, future, base, change) -> tuple[Table, list[str]]:
    """Rows Baseline + future years, a column per scenario (the Word report's
    annual table). Also returns the summary row: baseline, then every
    scenario x year change."""
    header = ["Year", *[ssp_label(s) for s in ssps]]
    rows: list[list[Cell | str]] = [["Baseline", *[Cell(fmt_range(*_reorder(base(s)), collapse=True)) for s in ssps]]]
    for y in future:
        rows.append([str(y), *[Cell(fmt_range(*_reorder(change(s, y)))) for s in ssps]])
    summary = [fmt_range(*_reorder(base(ssps[0])), collapse=True)]
    summary += [fmt_range(*_reorder(change(s, y))) for s in ssps for y in future]
    return Table(caption=caption, header=header, rows=rows), summary


def _chart_pair(short, xlabel, units, change_units, groups, projections, changes, suffix="") -> list[Series]:
    """Projections (bars) and Changes (box plots), side by side in the report."""
    charts = [Series(f"{short} Projections{suffix}", xlabel, f"{short} ({units})", groups, projections)]
    if changes:
        change_groups = [g for g in groups if g != "Baseline"] if xlabel == "Years" else groups
        charts.append(
            Series(
                f"{short} Changes{suffix}", xlabel, f"Changes ({change_units})", change_groups, changes, kind="change"
            )
        )
    return charts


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
    """Annual, seasonal and monthly groups, as in the Word report: each a table,
    then for the seasonal and monthly ones a Projections / Changes chart pair
    per future year."""
    accumulate = ind.name in ACCUMULATE
    anomaly = ind.name in ANOMALY
    period_units = ind.units if anomaly else "%"
    months = [m for m in MONTH_ABBR if m in [str(v) for v in da["month"].values]]
    annual_name = ind.name.replace("Monthly", "Annual")
    seasonal_name = ind.name.replace("Monthly", "Seasonal")

    def period_value(ssp, year, pth, members) -> float:
        vals = _pth(da, pth).sel(ssp=ssp, year=year, month=members).values
        return _aggregate(vals, accumulate)

    def period_triple(ssp, year, members) -> tuple[float, float, float]:
        return tuple(period_value(ssp, year, p, members) for p in PERCENTILES)

    def period_change(ssp, year, members) -> tuple[float, float, float]:
        return tuple(
            _change(period_value(ssp, year, p, members), period_value(ssp, baseline, p, members), anomaly)
            for p in PERCENTILES
        )

    def wide_table(caption, label, names, base, change) -> Table:
        """A row per season / month: baseline, then every scenario x year."""
        header = [label, "Baseline", *[f"{ssp_label(s)} - {y}" for s in ssps for y in future]]
        rows = [
            [
                n,
                Cell(fmt_range(*_reorder(base(n)), collapse=True)),
                *[Cell(fmt_range(*_reorder(change(s, y, n)))) for s in ssps for y in future],
            ]
            for n in names
        ]
        return Table(caption=caption, header=header, rows=rows)

    def per_year_charts(xlabel, names, base, value, change, change_units) -> list[Series]:
        charts: list[Series] = []
        for y in future:
            projections = {"Baseline": {n: base(n) for n in names}}
            projections.update({ssp_label(s): {n: value(s, y, n) for n in names} for s in ssps})
            changes = {ssp_label(s): {n: change(s, y, n) for n in names} for s in ssps} if change else {}
            charts += _chart_pair(short, xlabel, ind.units, change_units, names, projections, changes, f" {y}")
        return charts

    # 1. Annual: the year x scenario table and one chart pair.
    table, summary = _year_table(
        f"Table: {annual_name} Baseline ({ind.units}) and Future Changes ({period_units})",
        ssps,
        future,
        base=lambda s: period_triple(s, baseline, months),
        change=lambda s, y: period_change(s, y, months),
    )
    ind.summary_row = summary
    projections = {
        ssp_label(s): {
            ("Baseline" if y == baseline else str(y)): period_triple(s, y, months) for y in [baseline, *future]
        }
        for s in ssps
    }
    changes = {ssp_label(s): {str(y): period_change(s, y, months) for y in future} for s in ssps}
    ind.groups.append(
        DataGroup(
            table,
            _chart_pair(short, "Years", ind.units, period_units, ["Baseline", *map(str, future)], projections, changes),
            f"Figure: {annual_name} Baseline, Projections ({ind.units}) and Future Changes ({period_units}).",
        )
    )

    # 2. Seasonal.
    seasons = list(SEASONS)
    ind.groups.append(
        DataGroup(
            wide_table(
                f"Table: {seasonal_name} Baseline ({ind.units}) and Future Changes ({period_units})",
                "Season",
                seasons,
                base=lambda n: period_triple(ssps[0], baseline, SEASONS[n]),
                change=lambda s, y, n: period_change(s, y, SEASONS[n]),
            ),
            per_year_charts(
                "Seasons",
                seasons,
                base=lambda n: period_triple(ssps[0], baseline, SEASONS[n]),
                value=lambda s, y, n: period_triple(s, y, SEASONS[n]),
                change=lambda s, y, n: period_change(s, y, SEASONS[n]),
                change_units=period_units,
            ),
            f"Figure: {seasonal_name} Baseline, Projections ({ind.units}) and Future Changes ({period_units}).",
        )
    )

    # 3. Monthly: changes come from the Change dataset, as in the old engine.
    if ch is not None:
        ind.groups.append(
            DataGroup(
                wide_table(
                    f"Table: {ind.name} Baseline ({ind.units}) and Future Changes ({ind.change_units})",
                    "Month",
                    months,
                    base=lambda m: _triple(da, ssp=ssps[0], year=baseline, month=m),
                    change=lambda s, y, m: _triple(ch, ssp=s, year=y, month=m),
                ),
                per_year_charts(
                    "Months",
                    months,
                    base=lambda m: _triple(da, ssp=ssps[0], year=baseline, month=m),
                    value=lambda s, y, m: _triple(da, ssp=s, year=y, month=m),
                    change=lambda s, y, m: _triple(ch, ssp=s, year=y, month=m),
                    change_units=ind.change_units,
                ),
                f"Figure: {ind.name} Baseline, Projections ({ind.units}) and Future Changes ({ind.change_units}).",
            )
        )
