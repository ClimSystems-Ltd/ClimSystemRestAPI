"""PDF generator: the Physical Risk Report as PDF files.

One PDF per site plus Summary_Data_Tables.pdf and Summary_Score_Tables.pdf,
from the analysis in pdf_report_engine.py: HTML templates in assets/, rendered
with WeasyPrint.
"""

from __future__ import annotations

import base64
import datetime as dt
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from report_worker.climate_data import ClimateData
from report_worker.config import WorkerSettings
from report_worker.engine.pdf_jpkg import (
    ASSETS,
    render_series,
    satellite_map,
    section_blocks,
    section_items,
)
from report_worker.engine.pdf_report_engine import (
    REPORT_NAME,
    Indicator,
    SiteAnalysis,
    Table,
    analyse_site,
    ssp_label,
)

logger = logging.getLogger(__name__)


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
    charts: list[list[str]] | None = None  # rendered SVGs per data group
    lines: list[str] | None = None


_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(text: str, limit: int = 30) -> str:
    text = _UNSAFE.sub("_", text).strip().replace(" ", "_")
    return text[:limit] or "site"


def _write_pdf(html: str, path: Path) -> None:
    from weasyprint import HTML

    HTML(string=html, base_url=str(ASSETS)).write_pdf(str(path))


def site_score_summary(analysis: SiteAnalysis) -> Table:
    """The site's Climate Risk Score table: every indicator, with data or not, as in the Word report."""
    return Table(
        caption="Table: Climate Risk Score for the Baseline period and future risk score (1-10 levels)",
        # The Word report's summary keeps "SSP1-2.6 - 2030" (its section score tables drop the dash).
        header=["", "Baseline", *[f"{ssp_label(s)} - {y}" for s in analysis.ssps for y in analysis.future_years]],
        rows=[[ind.name, *ind.score_row] for ind in analysis.all_indicators if ind.score_row],
        kind="score",
    )


def render_site_html(
    site: dict,
    analysis: SiteAnalysis,
    maps: list[str],
    report_date: dt.date,
) -> str:
    items = section_items(site["properties"]["building_type"])
    building_type = site["properties"]["building_type"].strip().title()  # as the Word report shows it

    index_sections = []
    info_lines: dict[str, list[str]] = {}
    for key, line in analysis.information:
        info_lines.setdefault(key, []).append(line)
    for key in INDEX_SECTIONS:
        if key in info_lines:
            index_sections.append(
                _Section(
                    title=key,
                    blocks=section_blocks(key, items.get(key), keep_page_break=True) or [],
                    lines=info_lines[key],
                )
            )
    for s in index_sections:  # the contents list uses the section heading, e.g. "Earthquake Hazard"
        s.title = next((v for k, v in s.blocks if k == "heading"), s.title)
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
            _Section(
                title=title,
                blocks=blocks,
                indicator=ind,
                charts=[[render_series(c) for c in g.charts] for g in ind.groups],
            )
        )

    score_summary = site_score_summary(analysis)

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


def generate(
    job: dict,
    climate: ClimateData,
    out_dir: Path,
    settings: WorkerSettings,
    on_site_done: Callable[[int], None] | None = None,
) -> list[Path]:
    """One PDF per site plus Summary_Data_Tables.pdf and Summary_Score_Tables.pdf."""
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
        building_type = site["properties"]["building_type"].strip().title()
        name = f"SN{n + 1:02d}_{safe_filename(site['name'])}...{REPORT_NAME}.{safe_filename(building_type, 40)}.pdf"
        path = out_dir / name
        _write_pdf(html, path)
        files.append(path)
        logger.info("Site %d/%d done: %s", n + 1, len(job["sites"]), name)

        label = site["name"]
        for ind in analysis.all_indicators:
            units[ind.name] = ind.units
            data_rows.setdefault(ind.name, []).append([label, *ind.summary_row])
            if ind.score_row:
                score_rows.setdefault(ind.name, []).append([label, *ind.score_row])
        if on_site_done:
            on_site_done(n + 1)

    if header:
        data_tables = [
            Table(
                caption=f"Table: Annual {name.replace('Monthly ', '')} ({units[name]}) Summary.",
                header=["Address", *header],
                rows=rows,
            )
            for name, rows in data_rows.items()
        ]
        score_tables = [
            Table(
                caption=f"Table: Annual {name.replace('Monthly ', '')} Score (1-10) Summary.",
                header=["Address", *header],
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
    return files
